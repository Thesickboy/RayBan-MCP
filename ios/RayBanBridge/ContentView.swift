import SwiftUI

struct ContentView: View {
  @Bindable var model: BridgeModel
  @State private var micStatus = "?"
  @State private var micTick = 0

  private var micState: String {
    guard micTick >= 0 else { return "" }
    if model.audio.wake.running {
      return "ouvert (\(model.audio.wakeInput == "glasses" ? "lunettes" : "iPhone"))"
    }
    return model.audio.micAllowed ? "fermé" : "coupé"
  }

  var body: some View {
    NavigationStack {
      List {
        Section("Adresse à donner au PC") {
          LabeledContent("Réseau", value: model.networkText)
          if let warning = model.networkWarning {
            Text(warning).font(.footnote).foregroundStyle(.red)
          }
          LabeledContent("URL", value: model.address)
            .textSelection(.enabled)
          LabeledContent("Tailscale", value: model.tailscaleAddress ?? "VPN Tailscale coupé")
            .textSelection(.enabled)
          LabeledContent("Jeton", value: model.token)
            .font(.system(.body, design: .monospaced))
            .textSelection(.enabled)
          Button("Copier la commande de configuration") {
            UIPasteboard.general.string =
              "cli-anything-rayban config set --url \"\(model.allAddresses)\" --token \(model.token)"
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

        Section("Micro") {
          // `micTick` relit l'état chaque seconde : AudioService n'est pas observable.
          LabeledContent("État", value: micState)
            .foregroundStyle(micTick >= 0 && model.audio.wake.running ? .orange : .primary)
          Toggle("Autoriser le micro", isOn: Binding(
            get: { micTick >= 0 && model.audio.micAllowed },
            set: { on in model.audio.setMicAllowed(on); micTick += 1 }))
          Picker("Micro utilisé", selection: Binding(
            get: { micTick >= 0 ? model.audio.wakeMic : "glasses" },
            set: { mic in model.audio.setWakeMic(mic); micTick += 1 })) {
            Text("Lunettes (comme Meta)").tag("glasses")
            Text("iPhone (musique HD)").tag("phone")
          }
          Button("Filmer avec Meta (couper le micro)") {
            model.glasses.releaseSession()
            model.audio.setMicAllowed(false)
            micTick += 1
          }
          Text("Le micro s'ouvre seulement quand une conversation tourne sur le PC, et se ferme à la "
            + "fin (au plus 3 minutes après). Interrupteur coupé : rien ne peut le rouvrir.")
            .font(.footnote).foregroundStyle(.secondary)
        }

        Section("Essais") {
          Button("Démarrer le flux") {
            Task { _ = await model.route(HTTPRequest(method: "POST", path: "/v1/stream/start",
                                                     headers: ["authorization": "Bearer \(model.token)"],
                                                     body: Data())) }
          }
          Button("Arrêter le flux") { model.glasses.stopStream() }
          Button("Dire « Le pont fonctionne » (voix de l'iPhone)") {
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
          Text("Version \(BridgeModel.appVersion). L'app reste joignable en arrière-plan ; ouvre-la un instant "
            + "au début d'une conversation (iOS n'ouvre le micro que si elle est à l'écran). "
            + "Ne la ferme pas en jetant sa carte. Après un appel téléphonique, rouvre-la si le PC ne la joint plus.")
            .font(.footnote).foregroundStyle(.secondary)
        }
      }
      .navigationTitle("RayBan Bridge")
      .refreshable { model.refreshAddress() }
      .task {
        while !Task.isCancelled {
          try? await Task.sleep(nanoseconds: 1_000_000_000)
          micTick += 1
        }
      }
    }
  }
}
