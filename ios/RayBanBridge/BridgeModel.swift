import Foundation
import MWDATCamera
import Observation
import UIKit

/// État global de l'app + routage du protocole HTTP (docs/bridge-protocol.md).
@MainActor
@Observable
final class BridgeModel {
  static let port: UInt16 = 8790
  static let appVersion = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "?"

  let glasses = GlassesController()
  @ObservationIgnored let audio = AudioService()
  var token: String
  var serverState = "arrêté"
  var address: String = "—"
  var tailscaleAddress: String?
  var logLines: [String] = []
  var requestCount = 0

  /// Ce que l'utilisateur doit savoir sur sa connexion (ex. Tailscale coupé en 4G).
  var networkText = "—"
  var networkWarning: String?
  @ObservationIgnored private var server: HTTPServer?
  @ObservationIgnored private let network = NetworkWatcher()
  @ObservationIgnored private var networkTask: Task<Void, Never>?

  init() {
    if let saved = UserDefaults.standard.string(forKey: "token"), !saved.isEmpty {
      token = saved
    } else {
      token = Self.newToken()
      UserDefaults.standard.set(token, forKey: "token")
    }
    glasses.log = { [weak self] line in self?.log(line) }
    audio.log = { [weak self] line in self?.log(line) }
  }

  /// App au premier plan : seul moment où iOS permet d'activer l'audio d'arrière-plan.
  func becameActive() {
    refreshAddress()
    // Après un appel ou Siri, le son silencieux peut être arrêté sans qu'iOS le dise :
    // on vérifie qu'il tourne vraiment, pas seulement qu'il a déjà tourné.
    // Le micro, lui, ne s'ouvre pas ici : seulement quand le PC lance une conversation.
    if !audio.backgroundHealthy { audio.startBackgroundAudio() }
    server?.ensureRunning()
  }

  /// WiFi ↔ 4G/5G, VPN allumé ou coupé : les adresses changent, le serveur doit suivre.
  private func networkChanged(cellular: Bool, online: Bool) {
    networkTask?.cancel()
    networkTask = Task { @MainActor [weak self] in
      // L'adresse Tailscale arrive une à deux secondes après le nouveau réseau.
      for delay in [1.0, 4.0] {
        try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000))
        guard let self, !Task.isCancelled else { return }
        self.refreshAddress()
        let vpn = self.tailscaleAddress != nil
        let text = !online ? "hors ligne" : (cellular ? "4G/5G" : "WiFi") + (vpn ? " + Tailscale" : "")
        if text != self.networkText { self.log("réseau : \(text)") }
        self.networkText = text
        self.networkWarning = online && cellular && !vpn
          ? "En 4G/5G, le PC ne peut joindre l'iPhone que par Tailscale : ouvre l'app Tailscale et active le VPN."
          : nil
      }
      self?.server?.ensureRunning()
    }
  }

  static func newToken() -> String {
    let chars = Array("ABCDEFGHJKLMNPQRSTUVWXYZ23456789")
    return String((0..<8).map { _ in chars.randomElement()! })
  }

  func regenerateToken() {
    token = Self.newToken()
    UserDefaults.standard.set(token, forKey: "token")
    log("nouveau jeton")
  }

  func log(_ line: String) {
    let stamp = Date().formatted(date: .omitted, time: .standard)
    logLines.insert("\(stamp)  \(line)", at: 0)
    if logLines.count > 40 { logLines.removeLast() }
  }

  // MARK: - Serveur

  func startServer() {
    becameActive()
    guard server == nil else { return }
    let server = HTTPServer(port: Self.port) { [weak self] request in
      guard let self else { return .json(500, [:]) }
      return await self.route(request)
    }
    server.onStateChange = { [weak self] state in
      Task { @MainActor in
        self?.serverState = state
        self?.log("serveur : \(state)")
      }
    }
    do {
      try server.start()
      self.server = server
      network.start { [weak self] cellular, online in
        Task { @MainActor in self?.networkChanged(cellular: cellular, online: online) }
      }
    } catch {
      serverState = "échec : \(error.localizedDescription)"
    }
  }

  func refreshAddress() {
    address = currentWiFiAddress().map { "http://\($0):\(Self.port)" } ?? "pas de WiFi (utilise l'adresse Tailscale)"
    tailscaleAddress = currentTailscaleAddress().map { "http://\($0):\(Self.port)" }
  }

  /// Les deux adresses (WiFi puis Tailscale) : le PC prend celle qui répond.
  var allAddresses: String {
    [currentWiFiAddress(), currentTailscaleAddress()].compactMap { $0 }
      .map { "http://\($0):\(Self.port)" }.joined(separator: ";")
  }

  // MARK: - Routage

  func route(_ req: HTTPRequest) async -> HTTPResponse {
    requestCount += 1
    if req.method == "GET" && req.path == "/v1/ping" {
      return .json(200, ["app": "rayban-bridge", "protocol": 1])
    }
    guard req.headers["authorization"] == "Bearer \(token)" else {
      log("refusé (jeton) \(req.method) \(req.path)")
      return .error(.unauthorized)
    }
    // Une conversation interroge l'app toutes les quelques secondes : ne pas noyer le journal.
    if req.path != "/v1/listen" && req.path != "/v1/wake" && req.path != "/v1/status" {
      log("\(req.method) \(req.path)\(req.path == "/v1/say" ? " (voix générique de l'iPhone)" : "")")
    }
    guard let body = req.json() else { return .error(.badRequest("JSON invalide")) }
    do {
      switch (req.method, req.path) {
      case ("GET", "/v1/status"):
        return .json(200, status())
      case ("POST", "/v1/stream/start"):
        let res = try Self.parseResolution(body["resolution"] as? String ?? "medium")
        let fps = (body["fps"] as? Int) ?? 15
        guard [2, 7, 15, 24, 30].contains(fps) else { throw BridgeFailure.badRequest("fps invalide") }
        try await glasses.ensureStream(resolution: res, fps: UInt(fps))
        return .json(200, ["stream": streamInfo()])
      case ("POST", "/v1/stream/stop"):
        glasses.stopStream()
        return .json(200, ["stream": streamInfo()])
      case ("GET", "/v1/frame"):
        guard glasses.streamState == .streaming, let frame = glasses.frames.get(),
              let jpeg = frame.0.jpegData(compressionQuality: 0.8)
        else { throw BridgeFailure.noFrame }
        let image = frame.0
        let age = Int(Date().timeIntervalSince(frame.1) * 1000)
        return HTTPResponse(status: 200, contentType: "image/jpeg", body: jpeg,
                            headers: ["X-Frame-Age-Ms": "\(age)",
                                      "X-Width": "\(Int(image.size.width * image.scale))",
                                      "X-Height": "\(Int(image.size.height * image.scale))"])
      case ("POST", "/v1/photo"):
        let timeout = (body["timeout_s"] as? Double) ?? 15
        let jpeg = try await glasses.takePhoto(timeout: timeout)
        var headers: [String: String] = [:]
        if let img = UIImage(data: jpeg) {
          headers["X-Width"] = "\(Int(img.size.width * img.scale))"
          headers["X-Height"] = "\(Int(img.size.height * img.scale))"
        }
        log("photo \(jpeg.count / 1024) Ko")
        return HTTPResponse(status: 200, contentType: "image/jpeg", body: jpeg, headers: headers)
      case ("POST", "/v1/listen"):
        let seconds = (body["seconds"] as? Double) ?? 5
        guard (1...60).contains(seconds) else { throw BridgeFailure.badRequest("seconds doit être entre 1 et 60") }
        let lang = body["lang"] as? String ?? "fr-FR"
        let source = body["source"] as? String ?? "auto"
        guard ["auto", "glasses", "bluetooth", "phone"].contains(source) else { throw BridgeFailure.badRequest("source invalide") }
        var phrase: AudioService.PhraseOptions?
        if body["until_silence"] as? Bool ?? false {
          let silence = (body["silence_s"] as? Double) ?? 1.2
          let wait = (body["wait_s"] as? Double) ?? 8
          guard (0.3...5).contains(silence), (1...30).contains(wait) else {
            throw BridgeFailure.badRequest("silence_s doit être entre 0.3 et 5, wait_s entre 1 et 30")
          }
          phrase = .init(silence: silence, wait: wait)
        }
        let r = try await audio.listen(seconds: seconds, lang: lang,
                                       transcribe: body["transcribe"] as? Bool ?? true, source: source,
                                       phrase: phrase, cue: body["cue"] as? Bool ?? false,
                                       hints: body["hints"] as? [String] ?? [],
                                       audioWanted: body["include_audio"] as? Bool ?? true)
        // En conversation, l'app entend aussi ce qui ne lui est pas adressé : ne pas l'afficher.
        if phrase == nil || r.speech { log(phrase == nil ? "écoute \(r.source) : « \(r.transcript) »"
              : "écoute \(r.source) : \(r.speech ? "phrase reçue" : "silence")") }
        var reply: [String: Any] = ["transcript": r.transcript, "lang": lang, "source": r.source,
                                    "seconds": r.seconds, "speech": r.speech, "sample_rate": 16000]
        if body["include_audio"] as? Bool ?? true { reply["audio_wav_b64"] = r.wav.base64EncodedString() }
        return .json(200, reply)
      case ("POST", "/v1/wake"):
        let words = (body["words"] as? [String] ?? ["claude", "ollama"]).map(WakeListener.fold)
        let timeout = (body["timeout_s"] as? Double) ?? 25
        let silence = (body["silence_s"] as? Double) ?? 1.2
        let wait = (body["wait_s"] as? Double) ?? 6
        let maxSpeech = (body["max_seconds"] as? Double) ?? 30
        guard !words.isEmpty, (1...55).contains(timeout), (0.3...5).contains(silence),
              (1...30).contains(wait), (1...60).contains(maxSpeech) else {
          throw BridgeFailure.badRequest("words non vide, timeout_s 1-55, silence_s 0.3-5, wait_s 1-30, max_seconds 1-60")
        }
        let r = try await audio.waitForWake(words: words, lang: body["lang"] as? String ?? "fr-FR",
                                            hints: body["hints"] as? [String] ?? [], silence: silence,
                                            wait: wait, maxSpeech: maxSpeech, timeout: timeout,
                                            cue: body["cue"] as? Bool ?? true)
        if r.woke { log("réveil « \(r.word ?? "?") »") }
        var reply: [String: Any] = ["woke": r.woke, "word": r.word.map { $0 as Any } ?? NSNull(), "transcript": r.transcript,
                                    "source": "phone", "seconds": r.seconds, "speech": r.speech,
                                    "sample_rate": 16000]
        if r.woke && (body["include_audio"] as? Bool ?? true) { reply["audio_wav_b64"] = r.wav.base64EncodedString() }
        return .json(200, reply)
      case ("POST", "/v1/glasses/release"):
        glasses.releaseSession()
        return .json(200, ["released": true])
      case ("POST", "/v1/mic/close"):
        // Fin de conversation sur le PC : le micro se ferme tout de suite.
        audio.closeMic("conversation terminée")
        return .json(200, ["wake_listening": audio.wake.running])
      case ("POST", "/v1/wake_mic"):
        let mic = body["mic"] as? String ?? ""
        guard ["glasses", "phone"].contains(mic) else { throw BridgeFailure.badRequest("mic : glasses ou phone") }
        audio.setWakeMic(mic)
        return .json(200, ["wake_mic": audio.wakeMic, "wake_input": audio.wakeInput,
                           "wake_listening": audio.wake.running])
      case ("POST", "/v1/say"):
        let text = (body["text"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { throw BridgeFailure.badRequest("texte vide") }
        let r = try await audio.say(text: text, lang: body["lang"] as? String ?? "fr-FR",
                                    rate: Float((body["rate"] as? Double) ?? 0.5))
        return .json(200, ["spoken": true, "duration_s": (r.duration * 100).rounded() / 100,
                           "audio_route": r.route])
      case ("POST", "/v1/play"):
        guard let b64 = body["audio_b64"] as? String, let data = Data(base64Encoded: b64), !data.isEmpty
        else { throw BridgeFailure.badRequest("audio_b64 manquant ou invalide") }
        let r = try await audio.play(data)
        return .json(200, ["played": true, "duration_s": (r.duration * 100).rounded() / 100,
                           "audio_route": r.route])
      default:
        return .json(404, ["error": ["code": "not_found", "message": req.path]])
      }
    } catch {
      let failure = BridgeFailure.internalError(error)
      log("erreur \(failure.code) : \(failure.message)")
      return .error(failure)
    }
  }

  static func parseResolution(_ s: String) throws -> StreamingResolution {
    switch s {
    case "low": return .low
    case "medium": return .medium
    case "high": return .high
    default: throw BridgeFailure.badRequest("résolution invalide")
    }
  }

  func streamInfo() -> [String: Any] {
    let streaming = glasses.streamState == .streaming
    var info: [String: Any] = ["state": glasses.streamText]
    info["resolution"] = streaming ? GlassesController.resolutionText(glasses.resolution) : NSNull()
    info["fps"] = streaming ? Int(glasses.fps) : NSNull()
    if streaming, let frame = glasses.frames.get() {
      info["last_frame_age_ms"] = Int(Date().timeIntervalSince(frame.1) * 1000)
    } else {
      info["last_frame_age_ms"] = NSNull()
    }
    return info
  }

  func status() -> [String: Any] {
    let connected = !glasses.devices.isEmpty
    return [
      "app": "rayban-bridge",
      "protocol": 1,
      "version": Self.appVersion,
      "registration": glasses.registrationText,
      "device": ["connected": connected, "name": glasses.deviceName ?? NSNull()] as [String: Any],
      "session": glasses.sessionText,
      "stream": streamInfo(),
      "camera_available": glasses.isRegistered && connected && !glasses.wifiCameraFailed,
      "audio_route": AudioService.routeText(),
      "background_audio": audio.backgroundHealthy,
      "can_play": true,
      "can_wake": true,
      "wake_listening": audio.wake.running,
      "mic_allowed": audio.micAllowed,
      "network": networkText,
      "wake_mic": audio.wakeMic,
      "wake_input": audio.wakeInput,
    ]
  }
}
