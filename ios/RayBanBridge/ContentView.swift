import SwiftUI

struct ContentView: View {
  @Bindable var model: BridgeModel
  @State private var micStatus = "?"
  @State private var wakeTick = 0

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
              if r.mic && r.speech { model.audio.startWake(); wakeTick += 1 }
            }
          }
          LabeledContent("Micro / voix", value: micStatus)
        }

        Section("Écoute continue") {
          Toggle("Mot de réveil « Claude » (micro de l'iPhone)", isOn: Binding(
            get: { model.audio.wakeEnabled },
            set: { on in
              model.audio.wakeEnabled = on
              if on { model.audio.startWake() } else { model.audio.wake.stop(); model.audio.startBackgroundAudio() }
              wakeTick += 1
            }))
          Picker("Micro", selection: Binding(
            get: { wakeTick >= 0 ? model.audio.wakeMic : "glasses" },
            set: { mic in model.audio.setWakeMic(mic); wakeTick += 1 })) {
            Text("Lunettes (comme Meta)").tag("glasses")
            Text("iPhone (musique HD)").tag("phone")
          }
          Button("Filmer avec Meta (libérer les lunettes)") {
            model.glasses.releaseSession()
            model.audio.setWakeMic("phone")
            wakeTick += 1
          }
          LabeledContent("État", value: wakeTick >= 0 && model.audio.wake.running
                         ? "micro \(model.audio.wakeInput == "glasses" ? "des lunettes" : "de l'iPhone") ouvert" : "arrêtée")
          Text("Le micro reste ouvert : la musique n'est plus coupée (en qualité « appel » avec le "
            + "micro des lunettes). Le mot « Claude » est cherché seulement quand le PC attend ; "
            + "deux notes confirment qu'il t'a entendu.")
            .font(.footnote).foregroundStyle(.secondary)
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
