// Banc de Sources/AR/Obstacles.swift hors de l'iPhone (lancé par simu_app_obstacles.py) :
// mêmes types que l'app, réduits à ce dont la règle a besoin.
import Foundation
import simd

struct PhotoCamera {
    let transform: simd_float4x4
    let fx: Float, fy: Float, cx: Float, cy: Float
    let width: Float, height: Float
    var position: SIMD3<Float> { SIMD3(transform.columns.3.x, transform.columns.3.y, transform.columns.3.z) }
}

struct CaptureSettings: Codable {
    var obstacles: Obstacles
    /*OBSTACLES*/
}

struct Entree: Codable {
    var sol: Float, plafond: Float, voxel: Float, charpente: Float, fx: Float, w: Float, h: Float
    var cubes: [[Float]]
    var cams: [[Float]]          // 12 nombres : colonnes x, y, z de la rotation puis position
}

@main enum Banc {
    static func main() throws {
        let a = CommandLine.arguments
        let s = try JSONDecoder().decode(CaptureSettings.self, from: Data(contentsOf: URL(fileURLWithPath: a[1])))
        let r = ObstacleRules(s.obstacles)
        var zones: [ObstacleZone] = []
        for f in a[2...] {       // chaque fichier : l'état du scan après une passe de plus
            let e = try JSONDecoder().decode(Entree.self, from: Data(contentsOf: URL(fileURLWithPath: f)))
            let cams = e.cams.map { m in
                PhotoCamera(transform: simd_float4x4(columns: (SIMD4(m[0], m[1], m[2], 0), SIMD4(m[3], m[4], m[5], 0),
                                                               SIMD4(m[6], m[7], m[8], 0), SIMD4(m[9], m[10], m[11], 1))),
                            fx: e.fx, fy: e.fx, cx: e.w / 2, cy: e.h / 2, width: e.w, height: e.h)
            }
            let t = Date()
            let found = Obstacles.hidden(centers: e.cubes.map { SIMD3($0[0], $0[1], $0[2]) }, cams: cams, floorY: e.sol,
                                         ceilingY: e.plafond, voxel: e.voxel, charpente: e.charpente, rules: r)
            zones = Obstacles.update(zones, found: found, cams: cams, arFrame: 0, rules: r)
            FileHandle.standardError.write("\(Int(Date().timeIntervalSince(t) * 1000)) ms\n".data(using: .utf8)!)
            print(String(data: try JSONEncoder().encode(zones), encoding: .utf8)!)
        }
    }
}
