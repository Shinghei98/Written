#if !WRITTEN_STAGING
#error("Staging presentation settings cannot be used by the pilot.")
#endif

// Keep the shared tree's labels independent of OAuth and launch arguments.
enum AppConfig {
    static let xReplayEnabled = false
    static let internalAPIReplayEnabled = false
}

enum DebugLaunch {
    static let hidesSaplingArt = false
}
