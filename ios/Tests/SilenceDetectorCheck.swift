// Lancé en CI : swiftc SilenceDetector.swift SilenceDetectorCheck.swift && ./check
import Foundation

@main
struct Check {
  /// Joue un signal (niveau en dB selon le temps) et renvoie l'instant d'arrêt.
  static func run(_ level: (Double) -> Double) -> (stop: Double, speech: Bool) {
    var d = SilenceDetector(silence: 1.2, wait: 8, maxSpeech: 30)
    for i in 0..<2000 {
      let t = Double(i) * 0.05
      if d.feed(power: level(t), at: t) { return (t, d.heardSpeech) }
    }
    return (.infinity, d.heardSpeech)
  }

  static func expect(_ name: String, _ r: (stop: Double, speech: Bool),
                     _ range: ClosedRange<Double>, _ speech: Bool) {
    let ok = range.contains(r.stop) && r.speech == speech
    print("\(ok ? "OK  " : "FAIL") \(name) : arrêt à \(r.stop) s, voix = \(r.speech)")
    if !ok { exit(1) }
  }

  /// Voix : syllabes de 300 ms séparées de 100 ms.
  static func voice(_ t: Double, _ loud: Double, _ quiet: Double) -> Double {
    t.truncatingRemainder(dividingBy: 0.4) < 0.3 ? loud : quiet
  }

  static func main() {
    expect("silence", run { _ in -55 }, 7.9...8.1, false)
    expect("micro muet (Bluetooth qui démarre)", run { _ in -160 }, 7.9...8.1, false)
    expect("phrase de 1 à 4 s", run { t in (1...4).contains(t) ? voice(t, -20, -50) : -55 }, 4.8...5.4, true)
    expect("parle tout de suite", run { t in t < 3 ? voice(t, -20, -50) : -55 }, 3.8...4.4, true)
    expect("hésitation de 0,8 s", run { t in
      (1..<2).contains(t) || (2.8..<4).contains(t) ? voice(t, -20, -50) : -55 }, 4.8...5.4, true)
    expect("rue bruyante", run { t in (4...7).contains(t) ? voice(t, -15, -32) : -42 }, 7.8...8.4, true)
    expect("voix sans fin", run { t in voice(t, -20, -50) }, 29.9...30.4, true)
    expect("clic isolé", run { t in (2...2.06).contains(t) ? -5 : -55 }, 7.9...8.1, false)
  }
}
