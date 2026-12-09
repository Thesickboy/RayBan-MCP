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
  var logLines: [String] = []
  var requestCount = 0

  @ObservationIgnored private var server: HTTPServer?

  init() {
    if let saved = UserDefaults.standard.string(forKey: "token"), !saved.isEmpty {
      token = saved
    } else {
      token = Self.newToken()
      UserDefaults.standard.set(token, forKey: "token")
    }
    glasses.log = { [weak self] line in self?.log(line) }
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
    refreshAddress()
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
    } catch {
      serverState = "échec : \(error.localizedDescription)"
    }
  }

  func refreshAddress() {
    address = currentWiFiAddress().map { "http://\($0):\(Self.port)" } ?? "pas de WiFi"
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
    log("\(req.method) \(req.path)")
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
        guard ["auto", "glasses", "bluetooth"].contains(source) else { throw BridgeFailure.badRequest("source invalide") }
        let r = try await audio.listen(seconds: seconds, lang: lang,
                                       transcribe: body["transcribe"] as? Bool ?? true, source: source)
        log("écoute \(r.source) : « \(r.transcript) »")
        return .json(200, ["transcript": r.transcript, "lang": lang, "source": r.source,
                           "seconds": r.seconds, "sample_rate": 16000,
                           "audio_wav_b64": r.wav.base64EncodedString()])
      case ("POST", "/v1/say"):
        let text = (body["text"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { throw BridgeFailure.badRequest("texte vide") }
        let r = try await audio.say(text: text, lang: body["lang"] as? String ?? "fr-FR",
                                    rate: Float((body["rate"] as? Double) ?? 0.5))
        return .json(200, ["spoken": true, "duration_s": (r.duration * 100).rounded() / 100,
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
    ]
  }
}
