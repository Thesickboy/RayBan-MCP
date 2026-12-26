import AVFoundation
import Foundation
import Speech

/// Écoute continue façon « Hey Meta ».
///
/// Le micro de l'iPhone reste ouvert dans UNE configuration audio qui ne change plus
/// (lecture + enregistrement, sortie Bluetooth haute qualité A2DP, mélangée aux autres
/// apps). Avant, chaque écoute faisait basculer l'audio de l'iPhone : la musique se
/// coupait toutes les quelques secondes, et iOS refusait de relancer le micro en
/// arrière-plan. Ici le micro ne s'arrête jamais ; seule la reconnaissance du mot de
/// réveil s'allume quand le PC attend (`POST /v1/wake`), sur l'iPhone, sans envoyer
/// le son à Apple quand la langue le permet.
@MainActor
final class WakeListener {
  struct Result {
    let woke: Bool
    let word: String?
    let transcript: String
    let wav: Data
    let speech: Bool
    let seconds: Double
  }

  private enum Mode { case idle, waitingWake([String]), capturing, finishing }

  /// Recréé à chaque ouverture : après un changement de micro, l'ancien garde un format périmé
  /// (et un `installTap` avec le mauvais format fait planter l'app).
  private var engine = AVAudioEngine()
  /// Le micro DOIT-il être ouvert ? Sans ce drapeau, iOS signalant un changement de
  /// configuration juste après une coupure voulue, le micro se rouvrait tout seul.
  private var wanted = false
  private var restarting = false
  private let tap = WakeTap()
  private var recognizer: SFSpeechRecognizer?
  private var request: SFSpeechAudioBufferRecognitionRequest?
  private var task: SFSpeechRecognitionTask?
  private var mode: Mode = .idle
  private var waiter: CheckedContinuation<Result, Error>?
  private var token = UUID()
  private var lastText = ""
  private var word: String?
  private var captureStart = Date()
  private var mutedUntil = Date.distantPast
  private var generation = 0

  var playCue: () async -> Void = {}
  var log: (String) -> Void = { _ in }
  /// Le micro devait rester ouvert et iOS l'a fermé : à l'app de garder le son de fond en vie.
  var onLost: () -> Void = {}

  var running: Bool { wanted && engine.isRunning }
  /// iOS a arrêté le micro sans qu'on l'ait demandé (appel, Siri…).
  var lost: Bool { wanted && !engine.isRunning }

  init() {
    tap.onStop = { [weak self] in
      Task { @MainActor in self?.captureEnded() }
    }
    NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: nil,
                                           queue: .main) { [weak self] note in
      let source = (note.object as? AVAudioEngine).map { ObjectIdentifier($0) }
      Task { @MainActor in
        // Lunettes reconnectées, changement de sortie : iOS arrête le moteur.
        guard let self, self.lost, source == ObjectIdentifier(self.engine), !self.restarting
        else { return }
        // Pendant la bascule Bluetooth, le micro peut manquer un court instant : insister un peu.
        self.restarting = true
        defer { self.restarting = false }
        var last: Error?
        for _ in 0..<6 {
          guard self.lost else { return }  // coupé entre-temps, ou déjà reparti
          do { try self.start(); return } catch { last = error }
          try? await Task.sleep(nanoseconds: 400_000_000)
        }
        guard self.lost else { return }
        self.log("micro : fermé par iOS (\(last?.localizedDescription ?? "?"))")
        self.stop()
        self.onLost()
      }
    }
  }

  // MARK: - Moteur

  /// À lancer app au premier plan : iOS refuse d'ouvrir le micro depuis l'arrière-plan.
  func start() throws {
    if running { return }
    engine.stop()
    engine = AVAudioEngine()
    let input = engine.inputNode
    let format = input.outputFormat(forBus: 0)
    guard format.sampleRate > 0, format.channelCount > 0 else {
      throw BridgeFailure(status: 409, code: "no_device", message: "Micro de l'iPhone indisponible.")
    }
    input.installTap(onBus: 0, bufferSize: 1024, format: format, block: Self.tapBlock(tap))
    engine.prepare()
    try engine.start()
    wanted = true
  }

  /// Ferme vraiment le micro (le point orange disparaît). Sans effet s'il est déjà fermé.
  func stop(error: BridgeFailure = .micClosed) {
    let wasOpen = wanted
    wanted = false
    guard wasOpen || engine.isRunning else {
      finish(nil, error: error)  // sans effet si personne n'attend
      return
    }
    engine.stop()
    engine.inputNode.removeTap(onBus: 0)
    engine = AVAudioEngine()  // libère l'entrée micro de l'ancien moteur
    stopRecognition()
    _ = tap.endCapture()
    tap.forget()
    finish(nil, error: error)
  }

  /// Pendant que les lunettes parlent : ne pas s'entendre soi-même dire « Claude ».
  func mute(for seconds: Double? = nil) {
    tap.setMuted(true)
    if let seconds { mutedUntil = Date().addingTimeInterval(seconds) }
  }

  func unmute(after delay: Double = 0.4) {
    let until = Date().addingTimeInterval(delay)
    mutedUntil = until
    Task { @MainActor in
      try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000))
      if Date() >= self.mutedUntil { self.tap.setMuted(false) }
    }
  }

  // MARK: - Une écoute

  /// `requireWake` : attendre le mot de réveil (veille), puis la demande jusqu'au silence.
  /// Sinon : écouter tout de suite la phrase suivante (conversation en cours).
  func next(requireWake: Bool, words: [String], lang: String, hints: [String], silence: Double,
            wait: Double, maxSpeech: Double, timeout: Double, cue: Bool,
            audioWanted: Bool = true) async throws -> Result {
    guard running else {
      throw BridgeFailure(status: 409, code: "app_in_background",
                          message: "Écoute continue arrêtée : rouvre l'app RayBan Bridge au premier plan.")
    }
    guard waiter == nil else { throw BridgeFailure.busy }
    // Réglages gardés pour la demande qui suivra le mot de réveil.
    pending = (silence, wait, maxSpeech, cue)
    do {
      try startRecognition(lang: lang, hints: hints + words)
    } catch {
      // La transcription d'Apple peut manquer (4G faible, permission refusée) : le PC a le son
      // et transcrit lui-même. Seul le mot de réveil cherché sur l'iPhone en a besoin.
      if requireWake || !audioWanted { throw error }
      lastText = ""
      log("transcription de l'iPhone indisponible : le PC s'en charge")
    }
    let id = UUID()
    token = id
    if requireWake {
      mode = .waitingWake(words.map(Self.fold))
    } else {
      if cue {
        await playCue()
        // Micro coupé (ou rouvert ailleurs) pendant le bip : stop() n'a trouvé personne à
        // prévenir. Sans ce contrôle, l'écoute attendrait pour toujours un micro fermé.
        guard token == id, running else {
          if token == id { stopRecognition(); mode = .idle }
          throw BridgeFailure.micClosed
        }
      }
      beginCapture(includeRecent: false, silence: silence, wait: wait, maxSpeech: maxSpeech)
    }
    let limit = requireWake ? timeout : wait + maxSpeech + 5
    return try await withCheckedThrowingContinuation { cont in
      waiter = cont
      Task { @MainActor in
        try? await Task.sleep(nanoseconds: UInt64(limit * 1_000_000_000))
        guard self.token == id else { return }
        if case .waitingWake = self.mode {
          self.stopRecognition()
          self.finish(Result(woke: false, word: nil, transcript: "", wav: Data(), speech: false, seconds: limit))
        } else if case .capturing = self.mode {
          self.captureEnded()
        }
      }
    }
  }

  private var pending: (silence: Double, wait: Double, maxSpeech: Double, cue: Bool) = (1.2, 6, 30, true)

  private func beginCapture(includeRecent: Bool, silence: Double, wait: Double, maxSpeech: Double) {
    mode = .capturing
    captureStart = Date()
    tap.beginCapture(includeRecent: includeRecent, silence: silence, wait: wait, maxSpeech: maxSpeech)
  }

  /// Silence après la demande (ou durée maximale) : on attend le texte final d'Apple.
  private func captureEnded() {
    guard case .capturing = mode else { return }
    mode = .finishing
    request?.endAudio()
    let id = token
    Task { @MainActor in
      try? await Task.sleep(nanoseconds: 1_500_000_000)
      if self.token == id, case .finishing = self.mode { self.deliver() }
    }
  }

  private func deliver() {
    let (samples, heard) = tap.endCapture()
    let result = Result(woke: word != nil, word: word, transcript: lastText,
                        wav: Self.wav(samples), speech: heard || word != nil,
                        seconds: Date().timeIntervalSince(captureStart))
    stopRecognition()
    finish(result)
  }

  private func finish(_ result: Result?, error: Error? = nil) {
    mode = .idle
    word = nil
    token = UUID()
    guard let w = waiter else { return }
    waiter = nil
    if let result { w.resume(returning: result) } else { w.resume(throwing: error ?? BridgeFailure.busy) }
  }

  // MARK: - Reconnaissance

  private func startRecognition(lang: String, hints: [String]) throws {
    stopRecognition()
    guard SFSpeechRecognizer.authorizationStatus() == .authorized else { throw BridgeFailure.micPermission }
    if recognizer?.locale.identifier != lang { recognizer = SFSpeechRecognizer(locale: Locale(identifier: lang)) }
    guard let recognizer, recognizer.isAvailable else {
      throw BridgeFailure.badRequest("Reconnaissance vocale indisponible pour \(lang).")
    }
    let req = SFSpeechAudioBufferRecognitionRequest()
    req.shouldReportPartialResults = true
    req.contextualStrings = hints
    req.taskHint = .dictation
    if recognizer.supportsOnDeviceRecognition { req.requiresOnDeviceRecognition = true }
    lastText = ""
    request = req
    tap.setRequest(req)
    generation += 1
    task = recognizer.recognitionTask(with: req, resultHandler: Self.resultHandler(self, generation))
  }

  private func stopRecognition() {
    tap.setRequest(nil)
    request?.endAudio()
    task?.cancel()
    task = nil
    request = nil
  }

  fileprivate func recognized(_ text: String?, final: Bool, failed: Bool, generation gen: Int) {
    // Une reconnaissance annulée répond encore après coup : on l'ignore.
    guard gen == generation else { return }
    if let text { lastText = text }
    switch mode {
    case .waitingWake(let words):
      if let text, let found = Self.findWake(in: text, words: words) {
        word = found
        log("mot de réveil : « \(found) »")
        let p = pending
        // Les 2,5 s d'avant sont gardées : « Claude, aide-moi… » dit d'une traite arrive entier.
        beginCapture(includeRecent: true, silence: p.silence, wait: p.wait, maxSpeech: p.maxSpeech)
        if p.cue { Task { @MainActor in await self.playCue() } }
      } else if final || failed {
        // Apple a fermé la reconnaissance (silence prolongé, limite de durée) : on relance.
        let lang = recognizer?.locale.identifier ?? "fr-FR"
        let hints = request?.contextualStrings ?? []
        let gen = generation
        Task { @MainActor in
          try? await Task.sleep(nanoseconds: 300_000_000)  // pas de boucle folle si Apple refuse
          guard gen == self.generation, case .waitingWake = self.mode else { return }
          try? self.startRecognition(lang: lang, hints: hints)
        }
      }
    case .finishing:
      if final || failed { deliver() }
    case .capturing, .idle:
      break
    }
  }

  nonisolated private static func resultHandler(_ owner: WakeListener, _ gen: Int)
    -> (SFSpeechRecognitionResult?, Error?) -> Void {
    { [weak owner] result, error in
      let text = result?.bestTranscription.formattedString
      let final = result?.isFinal ?? false
      let failed = error != nil
      Task { @MainActor in owner?.recognized(text, final: final, failed: failed, generation: gen) }
    }
  }

  nonisolated private static func tapBlock(_ tap: WakeTap) -> AVAudioNodeTapBlock {
    { buffer, _ in tap.process(buffer) }
  }

  // MARK: - Outils

  /// Minuscules, sans accents : « Claude » = « claude », « Clôde » = « clode ».
  nonisolated static func fold(_ s: String) -> String {
    s.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: Locale(identifier: "fr_FR"))
  }

  nonisolated static func findWake(in text: String, words: [String]) -> String? {
    let tokens = fold(text).split(whereSeparator: { !$0.isLetter }).map(String.init)
    for w in words where tokens.contains(w) { return w }
    // Variantes fréquentes de la reconnaissance française pour « Claude ».
    if words.contains("claude"), tokens.contains(where: { ["clode", "claud", "klod", "clod"].contains($0) }) {
      return "claude"
    }
    return nil
  }

  /// WAV mono 16 bits, 16 kHz.
  nonisolated static func wav(_ samples: [Float], rate: Int = 16_000) -> Data {
    var pcm = Data(capacity: samples.count * 2)
    for s in samples {
      var v = Int16(max(-1, min(1, s)) * 32767).littleEndian
      withUnsafeBytes(of: &v) { pcm.append(contentsOf: $0) }
    }
    func le32(_ v: UInt32) -> Data { withUnsafeBytes(of: v.littleEndian) { Data($0) } }
    func le16(_ v: UInt16) -> Data { withUnsafeBytes(of: v.littleEndian) { Data($0) } }
    var out = Data("RIFF".utf8)
    out += le32(UInt32(36 + pcm.count)); out += Data("WAVEfmt ".utf8)
    out += le32(16); out += le16(1); out += le16(1)
    out += le32(UInt32(rate)); out += le32(UInt32(rate * 2)); out += le16(2); out += le16(16)
    out += Data("data".utf8); out += le32(UInt32(pcm.count)); out += pcm
    return out
  }
}

/// Côté fil audio : reçoit le son du micro (~20 ms à la fois), le passe à la
/// reconnaissance, garde les dernières secondes et détecte la fin de la phrase.
final class WakeTap: @unchecked Sendable {
  private let lock = NSLock()
  private let outFormat = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 16_000,
                                        channels: 1, interleaved: false)!
  private var converter: AVAudioConverter?
  private var request: SFSpeechAudioBufferRecognitionRequest?
  private var muted = false
  private var recent: [Float] = []
  private var capture: [Float]?
  private var detector: SilenceDetector?
  private var clock = 0.0
  private var captureStart = 0.0
  private var heard = false
  var onStop: (@Sendable () -> Void)?

  private static let recentSamples = 40_000  // 2,5 s

  func setRequest(_ r: SFSpeechAudioBufferRecognitionRequest?) { lock.lock(); request = r; lock.unlock() }
  func setMuted(_ m: Bool) { lock.lock(); muted = m; lock.unlock() }
  /// Micro fermé : ne rien garder de ce qui a été entendu.
  func forget() { lock.lock(); recent = []; converter = nil; lock.unlock() }

  func beginCapture(includeRecent: Bool, silence: Double, wait: Double, maxSpeech: Double) {
    lock.lock(); defer { lock.unlock() }
    capture = includeRecent ? recent : []
    heard = false
    detector = SilenceDetector(silence: silence, wait: wait, maxSpeech: maxSpeech)
    captureStart = clock
  }

  func endCapture() -> ([Float], Bool) {
    lock.lock(); defer { lock.unlock() }
    let samples = capture ?? []
    let wasHeard = detector?.heardSpeech ?? heard
    capture = nil
    detector = nil
    return (samples, wasHeard)
  }

  func process(_ buffer: AVAudioPCMBuffer) {
    lock.lock(); defer { lock.unlock() }
    if !muted { request?.append(buffer) }
    guard let mono = convert(buffer) else { return }
    clock += Double(mono.count) / 16_000
    recent.append(contentsOf: mono)
    if recent.count > Self.recentSamples { recent.removeFirst(recent.count - Self.recentSamples) }
    if capture != nil { capture?.append(contentsOf: muted ? [Float](repeating: 0, count: mono.count) : mono) }
    if var d = detector {
      let stop = d.feed(power: muted ? -60 : Self.decibels(mono), at: clock - captureStart)
      if stop {
        // Une seule alerte : on garde seulement « a-t-on entendu une voix ? ».
        heard = d.heardSpeech
        detector = nil
        let cb = onStop
        DispatchQueue.main.async { cb?() }
      } else {
        detector = d
      }
    }
  }

  private func convert(_ buffer: AVAudioPCMBuffer) -> [Float]? {
    if converter == nil || converter?.inputFormat != buffer.format {
      converter = AVAudioConverter(from: buffer.format, to: outFormat)
    }
    guard let converter else { return nil }
    let ratio = 16_000 / buffer.format.sampleRate
    let capacity = AVAudioFrameCount(Double(buffer.frameLength) * ratio + 64)
    guard let out = AVAudioPCMBuffer(pcmFormat: outFormat, frameCapacity: capacity) else { return nil }
    var fed = false
    var error: NSError?
    converter.convert(to: out, error: &error) { _, status in
      if fed { status.pointee = .noDataNow; return nil }
      fed = true
      status.pointee = .haveData
      return buffer
    }
    guard error == nil, let data = out.floatChannelData?[0] else { return nil }
    return Array(UnsafeBufferPointer(start: data, count: Int(out.frameLength)))
  }

  private static func decibels(_ x: [Float]) -> Double {
    guard !x.isEmpty else { return -60 }
    let mean = x.reduce(0) { $0 + $1 * $1 } / Float(x.count)
    return 10 * log10(Double(max(mean, 1e-10)))
  }
}
