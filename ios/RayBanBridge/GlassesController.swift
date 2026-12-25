import Foundation
import MWDATCamera
import MWDATCore
import Observation
import UIKit

/// Dernière image du flux, partagée entre le thread du SDK et le serveur HTTP.
final class FrameBox: @unchecked Sendable {
  private let lock = NSLock()
  private var image: UIImage?
  private var at: Date?

  func put(_ img: UIImage) {
    lock.lock(); image = img; at = Date(); lock.unlock()
  }
  func get() -> (UIImage, Date)? {
    lock.lock(); defer { lock.unlock() }
    guard let image, let at else { return nil }
    return (image, at)
  }
  func clear() {
    lock.lock(); image = nil; at = nil; lock.unlock()
  }
}

/// Pilote les lunettes via le SDK Meta Wearables (session, caméra, photo).
@MainActor
@Observable
final class GlassesController {
  // État observé par l'interface
  var registrationState: RegistrationState
  var devices: [DeviceIdentifier] = []
  var sessionState: DeviceSessionState?
  var streamState: StreamState = .stopped
  var resolution: StreamingResolution = .medium
  var fps: UInt = 15
  var previewImage: UIImage?
  var lastError: String?
  var wifiCameraFailed = false

  @ObservationIgnored let frames = FrameBox()
  @ObservationIgnored private let wearables: WearablesInterface
  @ObservationIgnored private let selector: AutoDeviceSelector
  @ObservationIgnored private var session: DeviceSession?
  /// Libère les lunettes un moment après la dernière photo / le dernier flux : tant qu'une
  /// session de l'app est ouverte, les lunettes peuvent refuser leurs propres vidéos (bouton,
  /// « Hey Meta »).
  @ObservationIgnored private var releaseTask: Task<Void, Never>?
  static let releaseAfter: TimeInterval = 15
  @ObservationIgnored private var camera: MWDATCamera.Camera?
  @ObservationIgnored private let sessionTokens = ListenerTokenBag()
  @ObservationIgnored private let streamTokens = ListenerTokenBag()
  @ObservationIgnored private var photoWaiter: CheckedContinuation<Data, Error>?
  @ObservationIgnored private var lastPreviewUpdate = Date.distantPast
  @ObservationIgnored private var tasks: [Task<Void, Never>] = []
  @ObservationIgnored var log: (String) -> Void = { _ in }

  init(wearables: WearablesInterface = Wearables.shared) {
    self.wearables = wearables
    self.selector = AutoDeviceSelector(wearables: wearables)
    self.registrationState = wearables.registrationState
    self.devices = wearables.devices
    tasks.append(Task { [weak self] in
      for await state in wearables.registrationStateStream() {
        self?.registrationState = state
      }
    })
    tasks.append(Task { [weak self] in
      for await ids in wearables.devicesStream() {
        self?.devices = ids
      }
    })
  }

  // MARK: - Informations

  var isRegistered: Bool { registrationState == .registered }

  var deviceName: String? {
    guard let id = devices.first, let device = wearables.deviceForIdentifier(id) else { return nil }
    return device.nameOrId()
  }

  var registrationText: String {
    switch registrationState {
    case .registered: return "registered"
    case .available: return "available"
    case .registering: return "registering"
    case .unavailable: return "unavailable"
    @unknown default: return "unknown"
    }
  }

  var sessionText: String {
    guard let s = sessionState else { return "none" }
    switch s {
    case .idle: return "idle"
    case .starting: return "starting"
    case .started: return "started"
    case .paused: return "paused"
    case .stopping: return "stopping"
    case .stopped: return "stopped"
    @unknown default: return "unknown"
    }
  }

  var streamText: String {
    switch streamState {
    case .stopped: return "stopped"
    case .waitingForDevice: return "waitingForDevice"
    case .starting: return "starting"
    case .streaming: return "streaming"
    case .paused: return "paused"
    case .stopping: return "stopping"
    @unknown default: return "unknown"
    }
  }

  static func resolutionText(_ r: StreamingResolution) -> String {
    switch r {
    case .low: return "low"
    case .medium: return "medium"
    case .high: return "high"
    @unknown default: return "unknown"
    }
  }

  // MARK: - Enregistrement / permissions (déclenchés depuis l'interface)

  func connect() async {
    do { try await wearables.startRegistration() } catch { report(error) }
  }

  func disconnect() async {
    do { try await wearables.startUnregistration() } catch { report(error) }
  }

  func requestCameraPermission() async {
    do {
      let status = try await wearables.requestPermission(.camera)
      log("permission caméra : \(status)")
    } catch { report(error) }
  }

  func handleURL(_ url: URL) async {
    do { _ = try await wearables.handleUrl(url) } catch { report(error) }
  }

  private func report(_ error: Error) {
    lastError = "\(error)"
    log("erreur : \(error)")
  }

  // MARK: - Session

  func ensureSession() async throws {
    guard isRegistered else { throw BridgeFailure.notRegistered }
    releaseTask?.cancel()
    releaseTask = nil
    if let s = session, s.state == .started { return }
    if let s = session, s.state == .paused {
      s.resume()
    } else if session == nil || session?.state == .stopped || session?.state == .idle {
      sessionTokens.clear()
      do {
        let s = try wearables.createSession(deviceSelector: selector)
        session = s
        s.statePublisher.listen { [weak self] state in
          Task { @MainActor in self?.sessionDidChange(state) }
        }.store(in: sessionTokens)
        s.errorPublisher.listen { [weak self] error in
          Task { @MainActor in self?.log("session : \(error)") }
        }.store(in: sessionTokens)
        try s.start()
      } catch let e as DeviceSessionError {
        session = nil
        if case .notRegistered = e { throw BridgeFailure.notRegistered }
        if case .noEligibleDevice = e { throw BridgeFailure.noDevice }
        throw BridgeFailure(status: 409, code: "no_device", message: "\(e)")
      }
    }
    try await waitUntil(timeout: 20, "démarrage de la session lunettes") {
      self.session?.state == .started
    }
  }

  private func sessionDidChange(_ state: DeviceSessionState) {
    sessionState = state
    if state == .stopped {
      camera = nil
      streamTokens.clear()
      streamState = .stopped
      frames.clear()
      failPhoto(BridgeFailure.noDevice)
    }
  }

  // MARK: - Flux caméra

  func ensureStream(resolution: StreamingResolution, fps: UInt) async throws {
    try await ensureSession()
    guard let session else { throw BridgeFailure.noDevice }
    if camera != nil, streamState == .streaming, resolution == self.resolution, fps == self.fps {
      return
    }
    if try await wearables.checkPermissionStatus(.camera) != .granted {
      throw BridgeFailure.cameraPermission
    }
    if let cam = camera {  // reconfiguration
      cam.stop()
      camera = nil
      streamTokens.clear()
      try await Task.sleep(nanoseconds: 300_000_000)
    }
    let config = StreamConfiguration(videoCodec: .raw, resolution: resolution, frameRate: fps)
    guard let cam = try session.addCamera(config: config) else {
      throw BridgeFailure.cameraUnavailable("impossible d'ajouter la caméra à la session")
    }
    camera = cam
    self.resolution = resolution
    self.fps = fps
    wifiCameraFailed = false
    let stream = cam.stream
    let frames = self.frames
    stream.statePublisher.listen { [weak self] state in
      Task { @MainActor in self?.streamState = state }
    }.store(in: streamTokens)
    stream.videoFramePublisher.listen { [weak self] frame in
      guard let image = frame.makeUIImage() else { return }
      frames.put(image)
      Task { @MainActor in self?.updatePreview(image) }
    }.store(in: streamTokens)
    stream.photoDataPublisher.listen { [weak self] photo in
      let data = photo.data
      Task { @MainActor in self?.finishPhoto(data) }
    }.store(in: streamTokens)
    stream.errorPublisher.listen { [weak self] error in
      Task { @MainActor in self?.streamError(error) }
    }.store(in: streamTokens)
    streamState = .starting
    stream.start()
    do {
      try await waitUntil(timeout: 30, "démarrage du flux caméra") {
        self.streamState == .streaming || self.wifiCameraFailed
      }
    } catch {
      stopStream()
      throw BridgeFailure.cameraUnavailable("le flux n'a pas démarré en 30 s")
    }
    if wifiCameraFailed {
      stopStream()
      throw BridgeFailure.cameraUnavailable(lastError ?? "liaison caméra avec les lunettes impossible")
    }
  }

  func stopStream() {
    camera?.stop()
    camera = nil
    streamTokens.clear()
    streamState = .stopped
    frames.clear()
    previewImage = nil
    scheduleRelease()
  }

  /// Ferme la session des lunettes si rien ne s'en sert pendant `releaseAfter` secondes.
  func scheduleRelease(after delay: TimeInterval = GlassesController.releaseAfter) {
    releaseTask?.cancel()
    releaseTask = Task { @MainActor [weak self] in
      try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000))
      guard let self, !Task.isCancelled, self.camera == nil else { return }
      self.releaseSession()
    }
  }

  /// Rend les lunettes à Meta (vidéos, photos, « Hey Meta »). Rouverte au prochain besoin.
  func releaseSession() {
    releaseTask?.cancel()
    releaseTask = nil
    guard let s = session else { return }
    if camera != nil { stopStreamOnly() }
    sessionTokens.clear()
    s.stop()
    session = nil
    sessionState = .stopped
    log("lunettes libérées (vidéos Meta possibles)")
  }

  private func stopStreamOnly() {
    camera?.stop()
    camera = nil
    streamTokens.clear()
    streamState = .stopped
    frames.clear()
  }

  private func updatePreview(_ image: UIImage) {
    guard Date().timeIntervalSince(lastPreviewUpdate) > 0.25 else { return }
    lastPreviewUpdate = Date()
    previewImage = image
  }

  private func streamError(_ error: StreamError) {
    lastError = error.localizedDescription
    log("flux : \(error.localizedDescription)")
    if case .deviceNotConnected = error { wifiCameraFailed = true }
    if case .photoCaptureFailed = error { failPhoto(BridgeFailure.internalError(error)) }
  }

  // MARK: - Photo

  @ObservationIgnored private var photoGeneration = 0

  func takePhoto(timeout: TimeInterval) async throws -> Data {
    let wasStreaming = camera != nil && streamState == .streaming
    if !wasStreaming {
      try await ensureStream(resolution: .medium, fps: 15)
    }
    defer { if !wasStreaming { stopStream() } }
    guard photoWaiter == nil else { throw BridgeFailure.busy }
    guard let stream = camera?.stream else { throw BridgeFailure.noFrame }
    photoGeneration += 1
    let generation = photoGeneration
    let data: Data = try await withCheckedThrowingContinuation { cont in
      photoWaiter = cont
      if !stream.capturePhoto(format: .jpeg) {
        photoWaiter = nil
        cont.resume(throwing: BridgeFailure.busy)
        return
      }
      Task { @MainActor [weak self] in
        try? await Task.sleep(nanoseconds: UInt64(timeout * 1_000_000_000))
        // Le minuteur d'une ancienne photo ne doit pas faire échouer la suivante.
        guard self?.photoGeneration == generation else { return }
        self?.failPhoto(BridgeFailure.timeout("photo"))
      }
    }
    return Self.asJPEG(data)
  }

  private func finishPhoto(_ data: Data) {
    guard let w = photoWaiter else { return }
    photoWaiter = nil
    w.resume(returning: data)
  }

  private func failPhoto(_ error: Error) {
    guard let w = photoWaiter else { return }
    photoWaiter = nil
    w.resume(throwing: error)
  }

  /// Le SDK peut livrer du HEIC : on convertit en JPEG pour le PC.
  static func asJPEG(_ data: Data) -> Data {
    if data.starts(with: [0xFF, 0xD8, 0xFF]) { return data }
    return UIImage(data: data)?.jpegData(compressionQuality: 0.9) ?? data
  }
}
