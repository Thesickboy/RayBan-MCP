import Foundation

/// Erreur du protocole (docs/bridge-protocol.md).
struct BridgeFailure: Error, Sendable {
  let status: Int
  let code: String
  let message: String

  static let unauthorized = BridgeFailure(status: 401, code: "unauthorized",
                                          message: "Jeton absent ou invalide.")
  static let notRegistered = BridgeFailure(
    status: 409, code: "not_registered",
    message: "App non enregistrée auprès de Meta AI : appuie sur « Connecter les lunettes » dans l'app.")
  static let noDevice = BridgeFailure(
    status: 409, code: "no_device",
    message: "Aucune paire de lunettes connectée (branches ouvertes ? Meta AI connecté ?).")
  static let noFrame = BridgeFailure(status: 409, code: "no_frame",
                                     message: "Le flux caméra ne tourne pas (POST /v1/stream/start).")
  static let busy = BridgeFailure(status: 409, code: "busy", message: "Une capture est déjà en cours.")
  static let cameraPermission = BridgeFailure(
    status: 403, code: "permission_denied",
    message: "Permission caméra non accordée : appuie sur « Autoriser la caméra » dans l'app.")
  static let background = BridgeFailure(
    status: 409, code: "app_in_background",
    message: "iOS bloque le son : rouvre l'app RayBan Bridge au premier plan (l'audio en "
      + "arrière-plan a été coupé, par exemple par un appel ou une autre app).")
  /// Coupé par l'utilisateur : le PC ne doit pas insister ni pouvoir le rouvrir.
  static let micOff = BridgeFailure(
    status: 409, code: "mic_off",
    message: "Micro coupé dans l'app RayBan Bridge : réactive « Autoriser le micro » pour parler à Claude.")
  static let micClosed = BridgeFailure(
    status: 409, code: "app_in_background",
    message: "Micro fermé : ouvre l'app RayBan Bridge un instant pour l'ouvrir (iOS l'interdit en arrière-plan).")
  static let micPermission = BridgeFailure(
    status: 403, code: "permission_denied",
    message: "Micro ou reconnaissance vocale refusés : Réglages iOS > RayBan Bridge.")

  static func cameraUnavailable(_ detail: String) -> BridgeFailure {
    BridgeFailure(status: 409, code: "camera_unavailable",
                  message: "Caméra indisponible : \(detail). Avec un Apple ID gratuit, utilise "
                    + "RayBanBridge-gratuit.ipa (caméra par Bluetooth, expérimental).")
  }
  static func timeout(_ what: String) -> BridgeFailure {
    BridgeFailure(status: 504, code: "timeout", message: "Délai dépassé : \(what).")
  }
  static func badRequest(_ what: String) -> BridgeFailure {
    BridgeFailure(status: 400, code: "bad_request", message: what)
  }
  static func internalError(_ error: Error) -> BridgeFailure {
    if let f = error as? BridgeFailure { return f }
    return BridgeFailure(status: 500, code: "internal", message: error.localizedDescription)
  }
}

/// Attend qu'une condition devienne vraie (sondage toutes les 100 ms).
@MainActor
func waitUntil(timeout: TimeInterval, _ what: String, _ condition: () -> Bool) async throws {
  let deadline = Date().addingTimeInterval(timeout)
  while !condition() {
    if Date() > deadline { throw BridgeFailure.timeout(what) }
    try await Task.sleep(nanoseconds: 100_000_000)
  }
}
