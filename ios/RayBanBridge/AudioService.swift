import AVFoundation
import UIKit
import Foundation
import Speech

/// Micro des lunettes (Bluetooth HFP, comme l'exemple CameraAccess de Meta),
/// transcription (reconnaissance vocale d'Apple) et synthèse vocale.
///
/// Arrière-plan : iOS refuse d'*activer* une session audio quand l'app n'est pas au
/// premier plan (« Session activation failed »). On garde donc la session active en
/// permanence avec un son silencieux en boucle (mode `audio` d'UIBackgroundModes) :
/// l'app n'est pas suspendue, le serveur HTTP reste joignable, et `say` marche écran
/// verrouillé. Après chaque phrase on revient à ce mode « veille » au lieu de couper.
@MainActor
final class AudioService: NSObject {
  private let synthesizer = AVSpeechSynthesizer()
  private var speechWaiter: CheckedContinuation<Void, Never>?
  private var currentUtterance: ObjectIdentifier?
  /// Une seule opération audio à la fois (écoute, voix iPhone, son du PC) : sinon une
  /// alerte qui parle pendant une écoute change la catégorie et casse l'enregistrement.
  private var busy = false
  private var keepAlive: AVAudioPlayer?
  private(set) var backgroundAudio = false
  private var speaking = false
  var log: (String) -> Void = { _ in }

  /// Micro ouvert pendant une conversation : voir WakeListener.
  ///
  /// Règle : le micro ne s'ouvre que si une conversation tourne sur le PC, et se referme
  /// tout seul quand le PC ne demande plus rien (`micIdleLimit`). L'interrupteur de l'app
  /// (`micAllowed`) l'emporte toujours : coupé, aucune demande du PC ne rouvre le micro.
  let wake = WakeListener()
  var micAllowed: Bool {
    get { UserDefaults.standard.object(forKey: "micAllowed") as? Bool ?? true }
    set { UserDefaults.standard.set(newValue, forKey: "micAllowed") }
  }
  static let micIdleLimit: TimeInterval = 180
  private var lastDemand = Date.distantPast
  private var monitor: Task<Void, Never>?
  private var recovery: Task<Void, Never>?
  private var backgroundTask = UIBackgroundTaskIdentifier.invalid
  private var activeRecorder: AVAudioRecorder?
  /// Micro de l'écoute continue : "glasses" (défaut, comme Meta : collé à la bouche, entend
  /// surtout l'utilisateur ; le Bluetooth reste en mode appel, la musique continue en qualité
  /// « appel ») ou "phone" (micro de l'iPhone, musique en haute qualité).
  var wakeMic: String {
    get { UserDefaults.standard.string(forKey: "wakeMic") ?? "glasses" }
    set { UserDefaults.standard.set(newValue, forKey: "wakeMic") }
  }
  private(set) var wakeInput = "none"
  var wakeOptions: AVAudioSession.CategoryOptions {
    wakeMic == "glasses" ? [.mixWithOthers, .allowBluetoothHFP, .defaultToSpeaker]
                         : [.mixWithOthers, .allowBluetoothA2DP, .defaultToSpeaker]
  }

  /// Change de micro. Micro fermé : seulement retenu, rien ne s'ouvre.
  func setWakeMic(_ mic: String) {
    guard mic != wakeMic else { return }
    wakeMic = mic
    guard wake.running else { return }
    wake.stop()
    openMic()
  }

  /// Interrupteur de l'app : coupe le micro et refuse les demandes du PC, ou les accepte de nouveau.
  func setMicAllowed(_ on: Bool) {
    micAllowed = on
    if !on { closeMic("coupé dans l'app") }
  }

  /// Ferme le micro et revient à la lecture seule (l'app reste joignable en arrière-plan).
  func closeMic(_ reason: String) {
    lastDemand = .distantPast  // conversation finie : une interruption ne doit pas rouvrir le micro
    let wasOpen = wake.running || wake.lost
    wake.stop(error: micAllowed ? .micClosed : .micOff)
    activeRecorder?.stop()
    wakeInput = "none"
    if busy && !wasOpen { return }  // une écoute ponctuelle finit seule et remet la lecture seule
    startBackgroundAudio()
    if wasOpen { log("micro : fermé (\(reason))") }
  }

  /// Une conversation demande le micro : l'ouvrir si besoin. iOS ne le permet qu'app à l'écran.
  private func demandMic() throws {
    guard micAllowed else { throw BridgeFailure.micOff }
    lastDemand = Date()
    if wake.running { return }
    guard UIApplication.shared.applicationState == .active else { throw BridgeFailure.micClosed }
    openMic()
    guard wake.running else {
      throw BridgeFailure(status: 500, code: "internal", message: "Micro impossible à ouvrir (voir le journal de l'app).")
    }
  }

  /// Toutes les 15 s : refermer un micro oublié, et vérifier que le son de fond tourne
  /// (sans lui, iOS met l'app en pause et le PC ne la joint plus).
  private func startMonitor() {
    guard monitor == nil else { return }
    monitor = Task { @MainActor [weak self] in
      while !Task.isCancelled {
        try? await Task.sleep(nanoseconds: 15_000_000_000)
        guard let self else { return }
        if self.wake.running, Date().timeIntervalSince(self.lastDemand) > Self.micIdleLimit {
          self.closeMic("plus de conversation sur le PC")
        }
        self.keepAwake("vérification")
      }
    }
  }

  /// Relance le son de fond s'il s'est arrêté. Vrai si l'app est à l'abri d'une mise en pause.
  @discardableResult
  func keepAwake(_ reason: String) -> Bool {
    if wake.lost {
      resumeBackgroundAudio(reason: reason)
      return backgroundHealthy
    }
    if keepAlive?.isPlaying == true { return true }
    if wake.running {
      _ = keepAlive?.play()
      return true
    }
    // Une écoute ou une phrase est en cours : ne pas toucher à l'audio, mais rien ne prouve
    // qu'il tourne encore ; `recover` doit continuer à surveiller.
    if busy || speaking { return false }
    log("audio de fond : relance (\(reason))")
    startBackgroundAudio()
    return backgroundHealthy
  }

  /// Appel, Siri, lunettes éteintes… : iOS vient de couper l'audio. On demande un peu de temps
  /// à iOS et on réessaie, sinon l'app est mise en pause et devient injoignable.
  private func recover(_ reason: String) {
    recovery?.cancel()
    recovery = Task { @MainActor [weak self] in
      self?.beginGrace()
      for _ in 0..<12 {
        try? await Task.sleep(nanoseconds: 2_000_000_000)
        guard let self, !Task.isCancelled else { return }
        if self.keepAwake(reason) { break }
      }
      self?.endGrace()
    }
  }

  private func beginGrace() {
    guard backgroundTask == .invalid else { return }
    backgroundTask = UIApplication.shared.beginBackgroundTask(withName: "audio") { [weak self] in
      Task { @MainActor in self?.endGrace() }
    }
  }

  private func endGrace() {
    guard backgroundTask != .invalid else { return }
    UIApplication.shared.endBackgroundTask(backgroundTask)
    backgroundTask = .invalid
  }

  override init() {
    super.init()
    synthesizer.delegate = self
    // Un appel qui sonne (sans décrocher) ne coupe plus l'audio de l'app.
    try? AVAudioSession.sharedInstance().setPrefersNoInterruptionsFromSystemAlerts(true)
    wake.playCue = { [weak self] in await self?.playCue() }
    wake.log = { [weak self] line in self?.log(line) }
    wake.onLost = { [weak self] in
      self?.wakeInput = "none"
      self?.startBackgroundAudio()
      self?.recover("micro fermé par iOS")
    }
    let center = NotificationCenter.default
    center.addObserver(forName: AVAudioSession.interruptionNotification, object: nil, queue: .main) {
      [weak self] note in
      let raw = note.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt
      Task { @MainActor in
        if raw == AVAudioSession.InterruptionType.began.rawValue {
          // Appel, Siri, alarme : iOS a coupé notre session. La fin n'est pas toujours
          // signalée : on le note pour que la réouverture de l'app relance l'audio.
          self?.backgroundAudio = false
          self?.log("audio : interrompu par iOS")
          self?.recover("après interruption")
        } else {
          self?.resumeBackgroundAudio(reason: "fin d'interruption")
        }
      }
    }
    // Lunettes éteintes ou hors de portée : iOS peut arrêter le son de fond avec elles.
    center.addObserver(forName: AVAudioSession.routeChangeNotification, object: nil, queue: .main) {
      [weak self] note in
      let raw = note.userInfo?[AVAudioSessionRouteChangeReasonKey] as? UInt
      guard raw == AVAudioSession.RouteChangeReason.oldDeviceUnavailable.rawValue else { return }
      Task { @MainActor in self?.recover("sortie audio débranchée") }
    }
    center.addObserver(forName: AVAudioSession.mediaServicesWereResetNotification, object: nil,
                       queue: .main) { [weak self] _ in
      Task { @MainActor in
        self?.keepAlive = nil
        self?.wake.stop()
        self?.resumeBackgroundAudio(reason: "services audio relancés")
      }
    }
  }

  // MARK: - Arrière-plan

  /// Ouvre le micro pour une conversation (app à l'écran). En cas d'échec : lecture seule.
  private func openMic() {
    do {
      let session = AVAudioSession.sharedInstance()
      try session.setCategory(.playAndRecord, mode: .default, options: wakeOptions)
      try session.setActive(true)
      let inputs = session.availableInputs ?? []
      let glasses = inputs.first(where: { $0.portType == .bluetoothHFP })
      let builtIn = inputs.first(where: { $0.portType == .builtInMic })
      if wakeMic == "glasses", let glasses {
        try? session.setPreferredInput(glasses)
        wakeInput = "glasses"
      } else {
        if let builtIn { try? session.setPreferredInput(builtIn) }
        wakeInput = "phone"
        if wakeMic == "glasses" { log("micro des lunettes absent : micro de l'iPhone à la place") }
      }
      if keepAlive == nil { keepAlive = try Self.silentPlayer() }
      _ = keepAlive?.play()
      try wake.start()
      backgroundAudio = true
      log("micro \(wakeInput == "glasses" ? "des lunettes" : "de l'iPhone") : ouvert")
    } catch {
      log("micro impossible à ouvrir : \(error.localizedDescription)")
      wake.stop()
      wakeInput = "none"
      startBackgroundAudio()
    }
  }

  /// À appeler au démarrage, app au premier plan (seul moment où l'activation est permise).
  func startBackgroundAudio() {
    startMonitor()
    let before = backgroundAudio
    do {
      try idleCategory()
      try AVAudioSession.sharedInstance().setActive(true)
      if keepAlive == nil { keepAlive = try Self.silentPlayer() }
      backgroundAudio = keepAlive?.play() ?? false
      if backgroundAudio != before || !backgroundAudio {
        log(backgroundAudio ? "audio en arrière-plan : actif" : "audio en arrière-plan : échec")
      }
    } catch {
      backgroundAudio = false
      log("audio en arrière-plan impossible : \(error.localizedDescription)")
    }
  }

  /// Vrai seulement si le son silencieux tourne vraiment (sinon iOS suspendra l'app).
  var backgroundHealthy: Bool {
    if wake.running { return true }
    return backgroundAudio && keepAlive?.isPlaying == true
  }

  private func resumeBackgroundAudio(reason: String) {
    guard keepAlive != nil || backgroundAudio else { return }
    log("audio : reprise (\(reason))")
    // iOS arrête aussi le moteur du micro pendant une interruption : le rouvrir si une
    // conversation est en cours, sinon revenir à la lecture seule.
    if micAllowed, Date().timeIntervalSince(lastDemand) < Self.micIdleLimit, !wake.running {
      wake.stop()
      openMic()
    } else if !wake.running {
      startBackgroundAudio()
    } else {
      _ = keepAlive?.play()
    }
  }

  /// Mode veille : lecture seule, mélangée aux autres apps (musique, appels non coupés).
  private func idleCategory() throws {
    try AVAudioSession.sharedInstance().setCategory(.playback, mode: .default, options: [.mixWithOthers])
  }

  /// Après une écoute ou une phrase : revenir en veille sans couper la session.
  private func backToIdle() {
    if wake.running { return }  // rien n'a changé : surtout ne pas toucher à l'audio
    let session = AVAudioSession.sharedInstance()
    try? session.setPreferredInput(nil)
    if backgroundAudio {
      try? idleCategory()
      if keepAlive?.isPlaying == false { _ = keepAlive?.play() }
    } else {
      startBackgroundAudio()  // jamais couper la session : iOS mettrait l'app en pause
    }
  }

  /// Une seconde de silence, jouée en boucle.
  private static func silentPlayer() throws -> AVAudioPlayer {
    let rate = 16_000.0
    guard let format = AVAudioFormat(standardFormatWithSampleRate: rate, channels: 1),
          let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(rate))
    else { throw BridgeFailure(status: 500, code: "internal", message: "Tampon audio impossible.") }
    buffer.frameLength = buffer.frameCapacity  // déjà rempli de zéros
    let url = FileManager.default.temporaryDirectory.appendingPathComponent("silence.caf")
    try write(buffer, to: url)
    let player = try AVAudioPlayer(contentsOf: url)
    player.numberOfLoops = -1
    player.volume = 0
    player.prepareToPlay()
    return player
  }

  /// Règle la catégorie ET active la session, en essayant des réglages de moins en moins
  /// exigeants : en arrière-plan, c'est l'activation qui échoue (« !int »), pas la catégorie.
  static func prepare(_ session: AVAudioSession, _ category: AVAudioSession.Category,
                      _ tries: [(AVAudioSession.Mode, AVAudioSession.CategoryOptions)]) throws {
    var last: Error?
    for (mode, options) in tries {
      do {
        try session.setCategory(category, mode: mode, options: options)
        try session.setActive(true)
        return
      } catch {
        last = error
      }
    }
    throw background(last)
  }

  /// Consigne claire, avec le code d'iOS pour le diagnostic.
  static func background(_ error: Error?) -> BridgeFailure {
    guard let ns = error as NSError? else { return .background }
    return BridgeFailure(status: 409, code: BridgeFailure.background.code,
                         message: BridgeFailure.background.message + " (code iOS \(ns.code))")
  }

  /// Parler par-dessus les autres apps : baisser leur son si iOS le permet (premier plan).
  static func playbackTries() -> [(AVAudioSession.Mode, AVAudioSession.CategoryOptions)] {
    var tries: [(AVAudioSession.Mode, AVAudioSession.CategoryOptions)] = []
    if UIApplication.shared.applicationState == .active { tries.append((.spokenAudio, [.duckOthers])) }
    tries.append((.spokenAudio, [.mixWithOthers]))
    tries.append((.default, [.mixWithOthers]))
    return tries
  }

  /// Attend son tour (une opération audio à la fois).
  private func acquire(waitUpTo seconds: Double) async throws {
    let deadline = Date().addingTimeInterval(seconds)
    while busy {
      if Date() > deadline { throw BridgeFailure.busy }
      try? await Task.sleep(nanoseconds: 50_000_000)
    }
    busy = true
  }

  // MARK: - Permissions

  func requestPermissions() async -> (mic: Bool, speech: Bool) {
    let mic = await AVAudioApplication.requestRecordPermission()
    let speech = await withCheckedContinuation { cont in
      SFSpeechRecognizer.requestAuthorization { cont.resume(returning: $0 == .authorized) }
    }
    return (mic, speech)
  }

  // MARK: - Route

  static func routeText() -> String {
    let outputs = AVAudioSession.sharedInstance().currentRoute.outputs
    guard let port = outputs.first?.portType else { return "other" }
    switch port {
    case .bluetoothA2DP, .bluetoothHFP, .bluetoothLE: return "glasses"
    case .builtInSpeaker, .builtInReceiver: return "phone"
    default: return "other"
    }
  }

  static var glassesMicAvailable: Bool {
    AVAudioSession.sharedInstance().availableInputs?.contains { $0.portType == .bluetoothHFP } ?? false
  }

  // MARK: - Écouter

  struct ListenResult {
    let wav: Data
    let transcript: String
    let source: String
    let seconds: Double
    let speech: Bool
  }

  /// Écoute « une phrase » : fin automatique au silence au lieu d'une durée fixe.
  struct PhraseOptions {
    let silence: Double
    let wait: Double
  }

  func listen(seconds: Double, lang: String, transcribe: Bool, source: String,
              phrase: PhraseOptions? = nil, cue: Bool = false, hints: [String] = [],
              audioWanted: Bool = true) async throws -> ListenResult {
    guard AVAudioApplication.shared.recordPermission == .granted else {
      throw BridgeFailure.micPermission
    }
    guard micAllowed else { throw BridgeFailure.micOff }
    try await acquire(waitUpTo: 3)
    defer { busy = false }
    guard micAllowed else { throw BridgeFailure.micOff }  // coupé pendant l'attente

    // `phrase` = conversation : micro gardé ouvert entre deux phrases (la musique n'est pas
    // hachée). Une écoute ponctuelle, elle, ouvre et referme le micro.
    if phrase != nil { try demandMic() }
    if wake.running {
      lastDemand = Date()
      // Micro déjà ouvert : on écoute la phrase suivante sans rien basculer.
      let r = try await wake.next(requireWake: false, words: [], lang: lang, hints: hints,
                                  silence: phrase?.silence ?? 1.2, wait: phrase?.wait ?? seconds,
                                  maxSpeech: seconds, timeout: seconds, cue: cue,
                                  audioWanted: audioWanted)
      lastDemand = Date()
      return ListenResult(wav: r.wav, transcript: r.transcript,
                          source: wakeInput == "glasses" ? "bluetooth" : "phone", seconds: r.seconds,
                          speech: r.speech)
    }

    let session = AVAudioSession.sharedInstance()
    defer { backToIdle() }
    // "phone" : micro de l'iPhone, son des lunettes laissé en A2DP (haute qualité) :
    // la musique n'est pas coupée par le passage du Bluetooth en mode appel.
    // En "auto", app en arrière-plan avec de la musique : iOS refuse le mode appel
    // des lunettes (« !int ») ; on prend alors directement le micro de l'iPhone.
    var phoneMic = source == "phone"
    if source == "auto" && UIApplication.shared.applicationState != .active && session.isOtherAudioPlaying {
      phoneMic = true
    }
    let phoneOptions: AVAudioSession.CategoryOptions = [.allowBluetoothA2DP, .mixWithOthers, .defaultToSpeaker]
    if phoneMic {
      try Self.prepare(session, .playAndRecord, [(.default, phoneOptions)])
    } else {
      do {
        try Self.prepare(session, .playAndRecord, [(.default, [.allowBluetoothHFP, .mixWithOthers])])
      } catch let failure as BridgeFailure where source == "auto" && failure.code == "app_in_background" {
        phoneMic = true
        try Self.prepare(session, .playAndRecord, [(.default, phoneOptions)])
      }
    }
    var used = "phone"
    if phoneMic {
      if let builtIn = session.availableInputs?.first(where: { $0.portType == .builtInMic }) {
        try? session.setPreferredInput(builtIn)
      }
    } else if let glasses = session.availableInputs?.first(where: { $0.portType == .bluetoothHFP }) {
      try session.setPreferredInput(glasses)
      used = "bluetooth"
      // Le Bluetooth met ~0,5 s à passer en mode appel : sans attendre, le bip et
      // les premiers mots sont perdus.
      try? await Task.sleep(nanoseconds: 450_000_000)
    } else if source != "auto" {
      throw BridgeFailure(status: 409, code: "no_device",
                          message: "Aucun micro Bluetooth : les lunettes ne sont pas reliées en audio à l'iPhone.")
    }

    let url = FileManager.default.temporaryDirectory.appendingPathComponent("listen-\(UUID().uuidString).wav")
    defer { try? FileManager.default.removeItem(at: url) }
    let settings: [String: Any] = [
      AVFormatIDKey: kAudioFormatLinearPCM,
      AVSampleRateKey: 16_000,
      AVNumberOfChannelsKey: 1,
      AVLinearPCMBitDepthKey: 16,
      AVLinearPCMIsFloatKey: false,
      AVLinearPCMIsBigEndianKey: false,
    ]
    if cue { await playCue() }
    guard micAllowed else { throw BridgeFailure.micOff }
    let recorder = try AVAudioRecorder(url: url, settings: settings)
    recorder.isMeteringEnabled = phrase != nil
    activeRecorder = recorder
    defer { recorder.stop(); activeRecorder = nil }
    guard recorder.record() else {
      throw BridgeFailure(status: 500, code: "internal", message: "L'enregistrement n'a pas démarré.")
    }
    var heard = true
    var duration = seconds
    if let phrase {
      var detector = SilenceDetector(silence: phrase.silence, wait: phrase.wait, maxSpeech: seconds)
      let start = Date()
      repeat {
        try await Task.sleep(nanoseconds: 50_000_000)
        recorder.updateMeters()
        duration = Date().timeIntervalSince(start)
      } while !detector.feed(power: Double(recorder.averagePower(forChannel: 0)), at: duration)
      heard = detector.heardSpeech
    } else {
      try await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
    }
    recorder.stop()
    let wav = try Data(contentsOf: url)

    var transcript = ""
    if transcribe && heard {
      // En conversation, le micro reste souvent ouvert : transcrire sur l'iPhone
      // quand la langue le permet, pour ne rien envoyer à Apple.
      transcript = try await Self.transcribe(url: url, lang: lang, hints: hints, preferOnDevice: phrase != nil)
    }
    return ListenResult(wav: wav, transcript: transcript, source: used, seconds: duration, speech: heard)
  }

  /// Attendre le mot de réveil, puis la demande (POST /v1/wake).
  func waitForWake(words: [String], lang: String, hints: [String], silence: Double, wait: Double,
                   maxSpeech: Double, timeout: Double, cue: Bool) async throws -> WakeListener.Result {
    guard AVAudioApplication.shared.recordPermission == .granted else { throw BridgeFailure.micPermission }
    try await acquire(waitUpTo: 3)
    defer { busy = false }
    try demandMic()
    return try await wake.next(requireWake: true, words: words, lang: lang, hints: hints, silence: silence,
                               wait: wait, maxSpeech: maxSpeech, timeout: timeout, cue: cue)
  }

  /// Petit bip « à toi de parler ». Sans importance s'il échoue.
  func playCue() async {
    let rate = 16_000.0
    let count = AVAudioFrameCount(rate * 0.12)
    guard let format = AVAudioFormat(standardFormatWithSampleRate: rate, channels: 1),
          let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: count),
          let samples = buffer.floatChannelData?[0] else { return }
    buffer.frameLength = count
    for i in 0..<Int(count) {
      let fade = sin(Double.pi * Double(i) / Double(count))
      samples[i] = Float(0.3 * fade * sin(2 * Double.pi * 880 * Double(i) / rate))
    }
    let url = FileManager.default.temporaryDirectory.appendingPathComponent("cue.caf")
    do {
      try Self.write(buffer, to: url)
      let player = try AVAudioPlayer(contentsOf: url)
      guard player.play() else { return }
      try await Task.sleep(nanoseconds: 200_000_000)
      player.stop()
    } catch {}
  }

  /// À part : le fichier n'est complet qu'une fois l'AVAudioFile libéré.
  private static func write(_ buffer: AVAudioPCMBuffer, to url: URL) throws {
    let file = try AVAudioFile(forWriting: url, settings: buffer.format.settings)
    try file.write(from: buffer)
  }

  private static func transcribe(url: URL, lang: String, hints: [String],
                                 preferOnDevice: Bool) async throws -> String {
    guard SFSpeechRecognizer.authorizationStatus() == .authorized else {
      throw BridgeFailure.micPermission
    }
    guard let recognizer = SFSpeechRecognizer(locale: Locale(identifier: lang)), recognizer.isAvailable
    else {
      throw BridgeFailure.badRequest("Reconnaissance vocale indisponible pour \(lang).")
    }
    let request = SFSpeechURLRecognitionRequest(url: url)
    request.shouldReportPartialResults = false
    request.contextualStrings = hints
    request.requiresOnDeviceRecognition = preferOnDevice && recognizer.supportsOnDeviceRecognition
    let once = Once<String>()
    return try await withCheckedThrowingContinuation { cont in
      once.set(cont)
      let task = recognizer.recognitionTask(with: request) { result, error in
        if let result, result.isFinal {
          once.finish(.success(result.bestTranscription.formattedString))
        } else if let error {
          // Silence : Apple renvoie une erreur « No speech detected » → transcription vide.
          let ns = error as NSError
          if ns.domain == "kAFAssistantErrorDomain" && (ns.code == 1110 || ns.code == 203) {
            once.finish(.success(""))
          } else {
            once.finish(.failure(error))
          }
        }
      }
      // Sans limite, une reconnaissance bloquée (réseau, arrière-plan) garderait l'app
      // occupée : après 15 s on abandonne, comme un silence.
      DispatchQueue.main.asyncAfter(deadline: .now() + 15) {
        _ = recognizer  // garde la reconnaissance en vie jusque-là
        if once.finish(.success("")) { task.cancel() }
      }
    }
  }

  // MARK: - Parler

  /// Pendant l'écoute continue, parler ne change pas l'audio : on attend seulement que la
  /// phrase précédente soit finie, et on coupe l'oreille pour ne pas s'entendre.
  private func acquireSpeaking() async throws {
    let deadline = Date().addingTimeInterval(45)
    while speaking {
      if Date() > deadline { throw BridgeFailure.busy }
      try? await Task.sleep(nanoseconds: 50_000_000)
    }
    speaking = true
  }

  func say(text: String, lang: String, rate: Float) async throws -> (duration: Double, route: String) {
    if wake.running {
      lastDemand = Date()  // Claude parle ou réfléchit : la conversation continue
      try await acquireSpeaking()
      defer { speaking = false }
      wake.mute()
      defer { wake.unmute() }
      return (await speakNow(text: text, lang: lang, rate: rate), Self.routeText())
    }
    try await acquire(waitUpTo: 45)
    defer { busy = false }
    let session = AVAudioSession.sharedInstance()
    defer { backToIdle() }
    // En arrière-plan, iOS refuse de baisser le son des autres apps (« !int ») :
    // on parle alors par-dessus, sans les baisser.
    try Self.prepare(session, .playback, Self.playbackTries())
    let route = Self.routeText()
    return (await speakNow(text: text, lang: lang, rate: rate), route)
  }

  private func speakNow(text: String, lang: String, rate: Float) async -> Double {
    let utterance = AVSpeechUtterance(string: text)
    utterance.voice = AVSpeechSynthesisVoice(language: lang)
    utterance.rate = max(AVSpeechUtteranceMinimumSpeechRate, min(AVSpeechUtteranceMaximumSpeechRate, rate))
    let start = Date()
    if synthesizer.isSpeaking { synthesizer.stopSpeaking(at: .immediate) }
    await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
      speechWaiter?.resume()
      speechWaiter = cont
      let id = ObjectIdentifier(utterance)
      currentUtterance = id
      synthesizer.speak(utterance)
      // Audio coupé par iOS en pleine phrase : la fin n'est jamais signalée. On n'attend pas plus.
      let limit = 10 + Double(text.count) / 6
      Task { @MainActor [weak self] in
        try? await Task.sleep(nanoseconds: UInt64(limit * 1_000_000_000))
        guard let self, self.currentUtterance == id else { return }
        self.synthesizer.stopSpeaking(at: .immediate)
        self.speechEnded(id)
      }
    }
    return Date().timeIntervalSince(start)
  }

  /// Seule la fin de LA phrase en cours compte (l'annulation d'une ancienne arrive en retard).
  fileprivate func speechEnded(_ id: ObjectIdentifier) {
    guard id == currentUtterance else { return }
    currentUtterance = nil
    speechWaiter?.resume()
    speechWaiter = nil
  }
}

// MARK: - Son fabriqué par le PC (voix personnalisée)

extension AudioService {
  /// Joue un fichier audio (WAV, MP3, M4A…) envoyé par le PC, dans les lunettes.
  func play(_ data: Data) async throws -> (duration: Double, route: String) {
    if wake.running {
      lastDemand = Date()  // Claude parle ou réfléchit : la conversation continue
      try await acquireSpeaking()
      defer { speaking = false }
      wake.mute()
      defer { wake.unmute() }
      return try await playNow(data, route: Self.routeText())
    }
    try await acquire(waitUpTo: 45)
    defer { busy = false }
    let session = AVAudioSession.sharedInstance()
    defer { backToIdle() }
    try Self.prepare(session, .playback, Self.playbackTries())
    return try await playNow(data, route: Self.routeText())
  }

  private func playNow(_ data: Data, route: String) async throws -> (duration: Double, route: String) {
    let player: AVAudioPlayer
    do {
      player = try AVAudioPlayer(data: data)
    } catch {
      throw BridgeFailure.badRequest("audio illisible (WAV, MP3 ou M4A attendu)")
    }
    let start = Date()
    let finished = PlaybackWaiter()
    player.delegate = finished
    player.prepareToPlay()
    guard player.play() else { throw BridgeFailure.badRequest("lecture audio impossible") }
    await finished.wait(max: player.duration + 2)
    player.stop()
    return (Date().timeIntervalSince(start), route)
  }
}

/// Attend la fin d'un AVAudioPlayer (avec une limite, au cas où la fin ne serait pas signalée).
final class PlaybackWaiter: NSObject, AVAudioPlayerDelegate, @unchecked Sendable {
  private var continuation: CheckedContinuation<Void, Never>?
  private let lock = NSLock()

  func wait(max seconds: Double) async {
    await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
      lock.lock(); continuation = cont; lock.unlock()
      DispatchQueue.main.asyncAfter(deadline: .now() + seconds) { [weak self] in self?.finish() }
    }
  }

  private func finish() {
    lock.lock(); let c = continuation; continuation = nil; lock.unlock()
    c?.resume()
  }

  func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) { finish() }
  func audioPlayerDecodeErrorDidOccur(_ player: AVAudioPlayer, error: Error?) { finish() }
}

extension AudioService: AVSpeechSynthesizerDelegate {
  nonisolated func speechSynthesizer(_ s: AVSpeechSynthesizer, didFinish u: AVSpeechUtterance) {
    let id = ObjectIdentifier(u)
    Task { @MainActor in self.speechEnded(id) }
  }

  nonisolated func speechSynthesizer(_ s: AVSpeechSynthesizer, didCancel u: AVSpeechUtterance) {
    let id = ObjectIdentifier(u)
    Task { @MainActor in self.speechEnded(id) }
  }
}

/// Reprend une continuation une seule fois, quel que soit le premier arrivé.
final class Once<T>: @unchecked Sendable {
  private let lock = NSLock()
  private var cont: CheckedContinuation<T, Error>?
  private var done = false

  func set(_ c: CheckedContinuation<T, Error>) {
    lock.lock(); cont = c; lock.unlock()
  }

  /// Vrai si c'est cet appel qui a terminé.
  @discardableResult
  func finish(_ result: Result<T, Error>) -> Bool {
    lock.lock()
    guard !done, let c = cont else { lock.unlock(); return false }
    done = true; cont = nil
    lock.unlock()
    c.resume(with: result)
    return true
  }
}
