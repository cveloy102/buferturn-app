import Foundation

enum MacBuild {
    // Preview deliberately has no migration from local QA identities. Keep
    // this namespace stable for future user builds and their local profile.
    static let releaseBundleID = "io.github.cveloy102.buferturn.macos"

    static var firstLaunchKey: String {
        return "BuferTURN.HasShownPanel"
    }

    static var versionFootnote: String {
        let version = Bundle.main.object(forInfoDictionaryKey: "BuferTURNVersion") as? String
        let label = Bundle.main.object(forInfoDictionaryKey: "BuferTURNDisplayVersion") as? String
                    ?? version ?? "BuferTURN"
        return label + " · обновление вручную"
    }
}
