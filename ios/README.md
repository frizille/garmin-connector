# Garmin Health Bridge (development preview)

The native iOS companion imports missing Garmin heart rate and resting heart rate
records through the existing AWS connector. It does not receive a Garmin key,
GitHub token, or AWS credentials. No health records are stored by the gateway.
All writes occur on the iPhone with HealthKit authorization.

## Build and install on a Mac

1. Install Xcode (iOS 17+ SDK), and install the XcodeGen project generator
   (for example, `brew install xcodegen`).
2. Clone the development branch. From its `ios` directory run `xcodegen generate`,
   then open `HealthBridge.xcodeproj`.
3. In Signing & Capabilities choose your Apple development team and a unique
   bundle identifier. Keep the HealthKit capability enabled. A provisioning
   profile that supports HealthKit is required. Choose your physical iPhone as
   the destination, build and run. HealthKit and background scheduling must be
   tested on the device. The project is not signed or precompiled.
4. Open the app and configure the gateway **HomepageUrl** (an HTTPS origin,
   not the /mcp URL), the bridge token, and the gateway's configured time zone.
   Save; the credential is stored in device-only Keychain.
5. Authorize reading AND writing Heart Rate and Resting Heart Rate in Health.
   In the bridge app confirm that both read permissions are enabled. Apple
   deliberately does not expose rejected read permissions to applications.
6. Start with a manual 1- or 2-day run and compare Garmin and Apple Health
   sample values/timestamps. Then choose 30 days to backfill a month, or up to
   90 days. Re-run and check that sample counts do not increase for days already
   imported. In Apple Health, newly written samples are attributed to this
   bridge app, not to Garmin Connect.

## Operation and limitations

- Background refresh asks iOS for execution at a later opportunity. It checks
  today and yesterday plus a rotating older date within the previous 30 days.
  A missed cycle is retried; a long gap can be backfilled manually. iOS may
  defer work, particularly when locked, force-quit, or low on power.
- The bridge imports all-day samples returned by Garmin, with their original
  epoch timestamps. For resting rate, one value per completed calendar day
  is assigned to local midnight in the configured time zone. Today's resting
  value is deliberately deferred until tomorrow, since it may change.
- Existing Health heart rate samples within one second and any resting rate
  on the same date are skipped, regardless of source. Existing records are
  never replaced or deleted. A stable HealthKit sync identifier provides
  additional protection for the bridge's own records. If read access is
  denied, existing records may not be visible; do not run imports in that
  situation. Concurrent native Garmin imports can still cause overlap.
- After verifying the bridge, optionally turn off native Garmin write
  permission for the two heart rate types **only** if you prefer the bridge as
  their primary source. Keep other permissions on. Do not delete historical
  Apple Health records. If you prefer to keep both sources, check for overlaps.
- Data availability depends on Garmin's API and the watch. Empty data is not
  replaced by estimated measurements; API errors stop the current batch so
  they are not misreported as no data. No sleep, HRV, SpO2, or other metrics
  are written in this initial release.
- The app does not provide medical advice or set clinical thresholds.
