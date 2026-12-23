import SwiftUI

struct ContentView: View {
  @Bindable var model: BridgeModel
  @State private var micStatus = "?"

  var body: some View {
    NavigationStack {
      List {
        Section("Adresse à donner au PC") {
          LabeledContent("URL", value: model.address)
            .textSelection(.enabled)
          LabeledContent("Tailscale", value: model.tailscaleAddress ?? "VPN Tailscale coupé")
            .textSelection(.enabled)
          LabeledContent("Jeton", value: model.token)
            .font(.system(.body, design: .monospaced))
            .textSelection(.enabled)
          Button("Copier la commande de configuration") {
            UIPasteboard.general.string =
              "cli-anything-rayban config set --url \(model.address) --token \(model.token)"
          }
          if let tailscale = model.tailscaleAddress {
            Button("Copier la commande (Tailscale, hors de la maison)") {
              UIPasteboard.general.string =
                "cli-anything-rayban config set --url \(tailscale) --token \(model.token)"
            }
          }
          Button("Nouveau jeton", role: .destructive) { model.regenerateToken() }
          LabeledContent("Serveur", value: model.serverState)
          LabeledContent("Requêtes reçues", value: "\(model.requestCount)")
        }

        Section("Lunettes") {
          LabeledContent("Meta AI", value: model.glasses.registrationText)
          LabeledContent("Lunettes", value: model.glasses.deviceName ?? "non connectées")
          LabeledContent("Session", value: model.glasses.sessionText)
          LabeledContent("Flux caméra", value: model.glasses.streamText)
          if model.glasses.isRegistered {
            Button("Déconnecter de Meta AI", role: .destructive) {
              Task { await model.glasses.disconnect() }
            }
          } else {
            Button("Connecter les lunettes (ouvre Meta AI)") {
              Task { await model.glasses.connect() }
            }
          }
        }

        Section("Permissions (à faire une fois)") {
          Button("Autoriser la caméra des lunettes (ouvre Meta AI)") {
            Task { await model.glasses.requestCameraPermission() }
          }
          .disabled(!model.glasses.isRegistered)
          Button("Autoriser micro + reconnaissance vocale") {
            Task {
              let r = await model.audio.requestPermissions()
              micStatus = "micro \(r.mic ? "✓" : "✗"), voix \(r.speech ? "✓" : "✗")"
            }
          }
          LabeledContent("Micro / voix", value: micStatus)
        }

        Section("Essais") {
          Button("Démarrer le flux") {
            Task { _ = await model.route(HTTPRequest(method: "POST", path: "/v1/stream/start",
                                                     headers: ["authorization": "Bearer \(model.token)"],
                                                     body: Data())) }
          }
          Button("Arrêter le flux") { model.glasses.stopStream() }
          Button("Dire « Le pont fonctionne »") {
            Task { _ = try? await model.audio.say(text: "Le pont fonctionne", lang: "fr-FR", rate: 0.5) }
          }
          if let img = model.glasses.previewImage {
            Image(uiImage: img).resizable().scaledToFit().frame(maxHeight: 320)
          }
          if let err = model.glasses.lastError {
            Text(err).font(.footnote).foregroundStyle(.red)
          }
        }

        Section("Journal") {
          ForEach(Array(model.logLines.enumerated()), id: \.offset) { _, line in
            Text(line).font(.system(.caption, design: .monospaced))
          }
        }

        Section {
          Text("Laisse l'app ouverte au premier plan : iOS coupe le serveur et la caméra "
            + "quand elle passe en arrière-plan. L'écran ne se met pas en veille tant qu'elle est ouverte.")
            .font(.footnote).foregroundStyle(.secondary)
        }
      }
      .navigationTitle("RayBan Bridge")
      .refreshable { model.refreshAddress() }
    }
  }
}
