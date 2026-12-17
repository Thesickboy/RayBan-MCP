import AVFoundation
import Foundation
import Speech

/// Micro des lunettes (Bluetooth HFP, comme l'exemple CameraAccess de Meta),
/// transcription (reconnaissance vocale d'Apple) et synthèse vocale.
@MainActor
final class AudioService: NSObject {
  private let synthesizer = AVSpeechSynthesizer()
  private var speechWaiter: CheckedContinuation<Void, Never>?
  private var busy = false

  override init() {
    super.init()
    synthesizer.delegate = self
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
              phrase: PhraseOptions? = nil, cue: Bool = false, hints: [String] = []) async throws -> ListenResult {
    guard !busy else { throw BridgeFailure.busy }
    busy = true
    defer { busy = false }
    guard AVAudioApplication.shared.recordPermission == .granted else {
      throw BridgeFailure.micPermission
    }

    let session = AVAudioSession.sharedInstance()
    try session.setCategory(.playAndRecord, mode: .default, options: [.allowBluetoothHFP])
    try session.setActive(true)
    var used = "phone"
    if let glasses = session.availableInputs?.first(where: { $0.portType == .bluetoothHFP }) {
      try session.setPreferredInput(glasses)
      used = "bluetooth"
    } else if source != "auto" {
      throw BridgeFailure(status: 409, code: "no_device",
                          message: "Aucun micro Bluetooth : les lunettes ne sont pas reliées en audio à l'iPhone.")
    }
    defer { try? session.setActive(false, options: .notifyOthersOnDeactivation) }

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
    let recorder = try AVAudioRecorder(url: url, settings: settings)
    recorder.isMeteringEnabled = phrase != nil
    defer { recorder.stop() }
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

  /// Petit bip « à toi de parler ». Sans importance s'il échoue.
  private func playCue() async {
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
    return try await withCheckedThrowingContinuation { cont in
      var done = false
      recognizer.recognitionTask(with: request) { result, error in
        if done { return }
        if let result, result.isFinal {
          done = true
          cont.resume(returning: result.bestTranscription.formattedString)
        } else if let error {
          done = true
          // Silence : Apple renvoie une erreur « No speech detected » → transcription vide.
          let ns = error as NSError
          if ns.domain == "kAFAssistantErrorDomain" && (ns.code == 1110 || ns.code == 203) {
            cont.resume(returning: "")
          } else {
            cont.resume(throwing: error)
          }
        }
      }
    }
  }

  // MARK: - Parler

  func say(text: String, lang: String, rate: Float) async throws -> (duration: Double, route: String) {
    let session = AVAudioSession.sharedInstance()
    try session.setCategory(.playback, mode: .spokenAudio, options: [.duckOthers])
    try session.setActive(true)
    defer { try? session.setActive(false, options: .notifyOthersOnDeactivation) }
    let route = Self.routeText()

    let utterance = AVSpeechUtterance(string: text)
    utterance.voice = AVSpeechSynthesisVoice(language: lang)
    utterance.rate = max(AVSpeechUtteranceMinimumSpeechRate, min(AVSpeechUtteranceMaximumSpeechRate, rate))
    let start = Date()
    if synthesizer.isSpeaking { synthesizer.stopSpeaking(at: .immediate) }
    await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
      speechWaiter?.resume()
      speechWaiter = cont
      synthesizer.speak(utterance)
    }
    return (Date().timeIntervalSince(start), route)
  }

  fileprivate func speechEnded() {
    speechWaiter?.resume()
    speechWaiter = nil
  }
}

extension AudioService: AVSpeechSynthesizerDelegate {
  nonisolated func speechSynthesizer(_ s: AVSpeechSynthesizer, didFinish u: AVSpeechUtterance) {
    Task { @MainActor in self.speechEnded() }
  }

  nonisolated func speechSynthesizer(_ s: AVSpeechSynthesizer, didCancel u: AVSpeechUtterance) {
    Task { @MainActor in self.speechEnded() }
  }
}
