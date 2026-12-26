import Foundation
import Network

/// Requête HTTP/1.1 minimale.
struct HTTPRequest: Sendable {
  let method: String
  let path: String
  let headers: [String: String]  // clés en minuscules
  let body: Data

  func json() -> [String: Any]? {
    guard !body.isEmpty else { return [:] }
    return (try? JSONSerialization.jsonObject(with: body)) as? [String: Any]
  }

  /// Analyse un tampon ; nil si la requête n'est pas encore complète.
  static func parse(_ buffer: Data) -> HTTPRequest? {
    let sep = Data("\r\n\r\n".utf8)
    guard let headEnd = buffer.range(of: sep) else { return nil }
    guard let head = String(data: buffer[buffer.startIndex..<headEnd.lowerBound], encoding: .utf8)
    else { return nil }
    var lines = head.components(separatedBy: "\r\n")
    let requestLine = lines.removeFirst().split(separator: " ")
    guard requestLine.count >= 2 else { return nil }
    var headers: [String: String] = [:]
    for line in lines {
      guard let colon = line.firstIndex(of: ":") else { continue }
      let key = line[..<colon].trimmingCharacters(in: .whitespaces).lowercased()
      let value = line[line.index(after: colon)...].trimmingCharacters(in: .whitespaces)
      headers[key] = value
    }
    let length = Int(headers["content-length"] ?? "0") ?? 0
    let bodyStart = headEnd.upperBound
    guard buffer.count - (bodyStart - buffer.startIndex) >= length else { return nil }
    let body = buffer[bodyStart..<(bodyStart + length)]
    var path = String(requestLine[1])
    if let q = path.firstIndex(of: "?") { path = String(path[..<q]) }
    return HTTPRequest(method: String(requestLine[0]).uppercased(), path: path,
                       headers: headers, body: Data(body))
  }
}

struct HTTPResponse: Sendable {
  var status: Int
  var contentType: String
  var body: Data
  var headers: [String: String] = [:]

  static func json(_ status: Int, _ object: Any) -> HTTPResponse {
    let data = (try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])) ?? Data("{}".utf8)
    return HTTPResponse(status: status, contentType: "application/json", body: data)
  }

  static func error(_ failure: BridgeFailure) -> HTTPResponse {
    .json(failure.status, ["error": ["code": failure.code, "message": failure.message]])
  }

  func serialize() -> Data {
    let reason = [200: "OK", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden",
                  404: "Not Found", 409: "Conflict", 413: "Payload Too Large", 500: "Internal Server Error",
                  504: "Gateway Timeout"][status] ?? "Status"
    var head = "HTTP/1.1 \(status) \(reason)\r\n"
    head += "Content-Type: \(contentType)\r\n"
    head += "Content-Length: \(body.count)\r\n"
    head += "Connection: close\r\n"
    for (k, v) in headers { head += "\(k): \(v)\r\n" }
    head += "\r\n"
    var out = Data(head.utf8)
    out.append(body)
    return out
  }
}

/// Serveur HTTP local (une requête par connexion, `Connection: close`).
final class HTTPServer: @unchecked Sendable {
  typealias Handler = @Sendable (HTTPRequest) async -> HTTPResponse

  private let port: UInt16
  private let handler: Handler
  private let queue = DispatchQueue(label: "rayban.http")
  private var listener: NWListener?
  private var wanted = false
  /// Taille maximale d'une requête (un son de ~2 min en base64 tient largement).
  static let maxRequestBytes = 25_000_000
  var onStateChange: (@Sendable (String) -> Void)?

  init(port: UInt16, handler: @escaping Handler) {
    self.port = port
    self.handler = handler
  }

  func start() throws {
    wanted = true
    let params = NWParameters.tcp
    params.allowLocalEndpointReuse = true
    guard let nwPort = NWEndpoint.Port(rawValue: port) else { return }
    let listener = try NWListener(using: params, on: nwPort)
    listener.stateUpdateHandler = { [weak self] state in
      switch state {
      case .ready: self?.onStateChange?("en écoute sur le port \(self?.port ?? 0)")
      case .failed(let error):
        // Changement de réseau (WiFi ↔ 4G, Tailscale), retour de veille : on reconstruit
        // l'écoute au lieu de rester sourd jusqu'au redémarrage de l'app.
        self?.onStateChange?("échec : \(error.localizedDescription), nouvel essai")
        self?.queue.asyncAfter(deadline: .now() + 1) { self?.restart() }
      case .waiting(let error): self?.onStateChange?("en attente du réseau (\(error.localizedDescription))")
      case .cancelled: self?.onStateChange?("arrêté")
      default: break
      }
    }
    listener.newConnectionHandler = { [weak self] connection in
      self?.accept(connection)
    }
    listener.start(queue: queue)
    self.listener = listener
  }

  func stop() {
    wanted = false
    listener?.cancel()
    listener = nil
  }

  /// Relance l'écoute si elle est tombée (à appeler aussi au retour au premier plan).
  func ensureRunning() {
    queue.async { [weak self] in
      guard let self, self.wanted else { return }
      switch self.listener?.state {
      case .some(.failed), .some(.cancelled), .some(.waiting), .none: self.restart()
      default: self.selfTest()
      }
    }
  }

  /// L'écoute se dit « prête » mais répond-elle ? Après une mise en pause ou un changement de
  /// réseau, iOS peut avoir repris le port sans prévenir. On s'appelle soi-même.
  private func selfTest() {
    guard let nwPort = NWEndpoint.Port(rawValue: port) else { return }
    let probe = NWConnection(host: "127.0.0.1", port: nwPort, using: .tcp)
    let answered = Flag()
    probe.stateUpdateHandler = { state in
      if case .ready = state {
        probe.send(content: Data("GET /v1/ping HTTP/1.1\r\nHost: localhost\r\n\r\n".utf8),
                   completion: .contentProcessed { _ in })
        probe.receive(minimumIncompleteLength: 1, maximumLength: 1024) { data, _, _, _ in
          if let data, !data.isEmpty { answered.value = true }
          probe.cancel()
        }
      }
    }
    probe.start(queue: queue)
    queue.asyncAfter(deadline: .now() + 4) { [weak self] in
      probe.cancel()
      guard let self, self.wanted, !answered.value else { return }
      self.onStateChange?("ne répondait plus, relance")
      self.restart()
    }
  }

  private func restart() {
    guard wanted else { return }
    listener?.stateUpdateHandler = nil
    listener?.cancel()
    listener = nil
    do {
      try start()
    } catch {
      onStateChange?("échec : \(error.localizedDescription), nouvel essai")
      queue.asyncAfter(deadline: .now() + 3) { [weak self] in self?.restart() }
    }
  }

  private func accept(_ connection: NWConnection) {
    connection.start(queue: queue)
    // Une requête doit arriver en entier en 30 s ; sinon on ferme (connexion à moitié ouverte).
    let received = Flag()
    queue.asyncAfter(deadline: .now() + 30) {
      if !received.value { connection.cancel() }
    }
    receive(on: connection, buffer: Data(), received: received)
  }

  private func receive(on connection: NWConnection, buffer: Data, received: Flag) {
    connection.receive(minimumIncompleteLength: 1, maximumLength: 1_048_576) {
      [weak self] data, _, isComplete, error in
      guard let self else { return }
      var buffer = buffer
      if let data { buffer.append(data) }
      if buffer.count > Self.maxRequestBytes {
        received.value = true
        let tooBig = HTTPResponse.json(413, ["error": ["code": "bad_request",
                                                        "message": "requête trop grosse (25 Mo max)"]])
        connection.send(content: tooBig.serialize(), completion: .contentProcessed { _ in connection.cancel() })
      } else if let request = HTTPRequest.parse(buffer) {
        received.value = true
        let handler = self.handler
        Task {
          let response = await handler(request)
          connection.send(content: response.serialize(), completion: .contentProcessed { _ in
            connection.cancel()
          })
        }
      } else if isComplete || error != nil {
        connection.cancel()
      } else {
        self.receive(on: connection, buffer: buffer, received: received)
      }
    }
  }
}

/// Drapeau lu et écrit sur la file du serveur uniquement.
final class Flag: @unchecked Sendable {
  var value = false
}

/// Suit le réseau de l'iPhone (WiFi, 4G/5G, VPN).
final class NetworkWatcher: @unchecked Sendable {
  private let monitor = NWPathMonitor()
  private let queue = DispatchQueue(label: "rayban.network")

  /// `onChange(cellular, online)` à chaque changement de réseau.
  func start(_ onChange: @escaping @Sendable (Bool, Bool) -> Void) {
    monitor.pathUpdateHandler = { path in
      onChange(!path.usesInterfaceType(.wifi) && path.usesInterfaceType(.cellular),
               path.status == .satisfied)
    }
    monitor.start(queue: queue)
  }
}

/// Adresse IPv4 WiFi (en0) de l'iPhone.
func currentWiFiAddress() -> String? {
  ipv4Addresses().first { $0.name == "en0" }?.address
}

/// Adresse Tailscale (VPN, plage 100.64.0.0/10) : pour joindre l'iPhone hors de la maison.
func currentTailscaleAddress() -> String? {
  ipv4Addresses().first { iface in
    let parts = iface.address.split(separator: ".").compactMap { Int($0) }
    return iface.name.hasPrefix("utun") && parts.count == 4 && parts[0] == 100 && (64...127).contains(parts[1])
  }?.address
}

private func ipv4Addresses() -> [(name: String, address: String)] {
  var out: [(name: String, address: String)] = []
  var ifaddr: UnsafeMutablePointer<ifaddrs>?
  guard getifaddrs(&ifaddr) == 0, let first = ifaddr else { return out }
  defer { freeifaddrs(ifaddr) }
  for ptr in sequence(first: first, next: { $0.pointee.ifa_next }) {
    let iface = ptr.pointee
    guard let addr = iface.ifa_addr, addr.pointee.sa_family == UInt8(AF_INET) else { continue }
    var host = [CChar](repeating: 0, count: Int(NI_MAXHOST))
    getnameinfo(addr, socklen_t(addr.pointee.sa_len), &host, socklen_t(host.count), nil, 0, NI_NUMERICHOST)
    out.append((String(cString: iface.ifa_name), String(cString: host)))
  }
  return out
}
