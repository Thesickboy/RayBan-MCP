import Foundation

/// Décide quand une phrase est finie, à partir du volume du micro (dBFS).
/// Le bruit de fond est le minimum des 3 dernières secondes : la voix a toujours
/// des trous, un bruit constant (rue, ventilateur) non.
/// Sans dépendance iOS : testé en CI par ios/Tests/SilenceDetectorCheck.swift.
struct SilenceDetector {
  let silence: Double      // silence qui termine la phrase (s)
  let wait: Double         // attente maximale du premier mot (s)
  let maxSpeech: Double    // durée maximale de la phrase (s)

  private(set) var speechStart: Double?
  private var lastVoice = 0.0
  private var voicedRun = 0
  private var history: [(time: Double, power: Double)] = []

  private static let window = 3.0
  private static let quietFloor = -50.0   // supposé tant que la fenêtre n'est pas pleine
  private static let margin = 12.0        // la voix dépasse le bruit d'au moins 12 dB

  init(silence: Double, wait: Double, maxSpeech: Double) {
    self.silence = silence
    self.wait = wait
    self.maxSpeech = maxSpeech
  }

  var heardSpeech: Bool { speechStart != nil }

  /// À appeler toutes les ~50 ms. Renvoie `true` quand il faut arrêter l'écoute.
  mutating func feed(power: Double, at time: Double) -> Bool {
    let level = power.isFinite ? max(power, -60) : -60
    history.append((time, level))
    history.removeAll { time - $0.time > Self.window }
    var floor = history.map(\.power).min() ?? Self.quietFloor
    if time < Self.window { floor = min(floor, Self.quietFloor) }

    if level > floor + Self.margin {
      voicedRun += 1
      if voicedRun >= 3 {  // ~150 ms d'affilée : ignore les clics
        if speechStart == nil { speechStart = time }
        lastVoice = time
      }
    } else {
      voicedRun = 0
    }

    guard let start = speechStart else { return time >= wait }
    return time - lastVoice >= silence || time - start >= maxSpeech
  }
}
