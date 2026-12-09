import MWDATCore
import SwiftUI

@main
struct RayBanBridgeApp: App {
  @State private var model: BridgeModel
  @Environment(\.scenePhase) private var scenePhase

  init() {
    do {
      try Wearables.configure()
    } catch {
      NSLog("[RayBanBridge] Wearables.configure a échoué : \(error)")
    }
    _model = State(wrappedValue: BridgeModel())
  }

  var body: some Scene {
    WindowGroup {
      ContentView(model: model)
        .onAppear {
          UIApplication.shared.isIdleTimerDisabled = true
          model.startServer()
        }
        .onOpenURL { url in
          // Rappel de Meta AI (enregistrement / permissions) : on ne transmet au SDK
          // que les liens qui portent metaWearablesAction.
          guard let comps = URLComponents(url: url, resolvingAgainstBaseURL: false),
                comps.queryItems?.contains(where: { $0.name == "metaWearablesAction" }) == true
          else { return }
          Task { await model.glasses.handleURL(url) }
        }
        .onChange(of: scenePhase) { _, phase in
          if phase == .active { model.refreshAddress() }
        }
    }
  }
}
