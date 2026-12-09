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
  }

  func listen(seconds: Double, lang: String, transcribe: Bool, source: String) async throws -> ListenResult {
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
    let recorder = try AVAudioRecorder(url: url, settings: settings)
    guard recorder.record() else {
      throw BridgeFailure(status: 500, code: "internal", message: "L'enregistrement n'a pas démarré.")
    }
    try await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
    recorder.stop()
    let wav = try Data(contentsOf: url)

    var transcript = ""
    if transcribe {
      transcript = try await Self.transcribe(url: url, lang: lang)
    }
    return ListenResult(wav: wav, transcript: transcript, source: used, seconds: seconds)
  }

  private static func transcribe(url: URL, lang: String) async throws -> String {
    guard SFSpeechRecognizer.authorizationStatus() == .authorized else {
      throw BridgeFailure.micPermission
    }
    guard let recognizer = SFSpeechRecognizer(locale: Locale(identifier: lang)), recognizer.isAvailable
    else {
      throw BridgeFailure.badRequest("Reconnaissance vocale indisponible pour \(lang).")
    }
    let request = SFSpeechURLRecognitionRequest(url: url)
    request.shouldReportPartialResults = false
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
