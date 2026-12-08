# Rivelle for iOS

This is the native iPhone and iPad companion to the Android app. It connects to the existing Rivelle API at `https://rivelletimetables.com/api/`.

## Open and run

1. Open `Rivelle.xcodeproj` in Xcode on a Mac.
2. Select the **Rivelle** scheme and an iOS 16 or later simulator, or connect an iPhone.
3. In the app target’s **Signing & Capabilities**, choose your Apple development team. The current bundle identifier is `com.rivelle.timetable`; change it if that identifier is already registered.
4. Run the app and sign in with an existing Rivelle email and password.

## Build in the cloud and install from Windows

Without a Mac, GitHub builds the app: `.github/workflows/ios-build.yml` runs on a GitHub-hosted Mac whenever something under `ios/` changes on `main`, or by hand from **Actions > iOS build > Run workflow**. A finished run has **Rivelle-unsigned-ipa** under Artifacts; a failed one lists the compile errors at the top of its page.

To put it on an iPhone from a Windows laptop, with a free Apple ID:

1. Install **iTunes** (from apple.com, not the Microsoft Store) or Apple's **Apple Devices** app, for the iPhone's USB drivers, and **Sideloadly** (sideloadly.io).
2. Download and unzip the artifact to get `Rivelle-unsigned.ipa`.
3. Connect the iPhone by cable, unlock it and tap **Trust**.
4. In Sideloadly, choose the iPhone, drag in the `.ipa`, enter your Apple ID and press **Start**. It signs the app with your Apple ID and installs it.
5. On the iPhone: **Settings > General > VPN & Device Management**, tap your Apple ID and **Trust** it. On iOS 16, also turn on **Settings > Privacy & Security > Developer Mode** (the phone restarts).

A free Apple ID's signature lasts **7 days**: after that the app won't open until it's installed again from Sideloadly (no data is lost). At most three sideloaded apps at a time. A paid Apple Developer account removes both limits and allows TestFlight.

## Supported devices

iOS 16 and later, on iPhone and iPad - so older phones still in use at schools, such as the iPhone 8 and iPhone X (which stop at iOS 16), run it too. Where SwiftUI's newer pieces need iOS 17 the app uses an iOS 16 equivalent: `EmptyStateView` (in `RivelleApp.swift`) draws Apple's `ContentUnavailableView` on iOS 17 and the same layout on iOS 16. Keep new code to iOS 16 APIs, or put iOS 17 ones behind `if #available(iOS 17.0, *)`.

## Included

- Email sign-in and password-reset request, session storage in Keychain, accepting the current Terms, and school selection.
- Timetable views for the signed-in teacher, other teachers, and classes.
- Admin substitution setup, teacher absence selection, suggested cover choices, saving, email, and sharing.
- A teacher’s upcoming “My substitutions” list and cover summary for viewers.
- Theme selection, teacher identity selection, local cover notifications on app refresh, and an offline snapshot.
- The Rivelle wordmark as the app icon.
- An Apple privacy manifest declaring the app’s UserDefaults reason and app-functionality account data.

## Not configured yet

- Native Google sign-in needs an iOS OAuth client ID and a redirect URL registered in Google Cloud. The app currently supports the backend’s email/password sign-in.
- Notifications are checked when the app opens or is refreshed. Background delivery needs APNs credentials and a server push-notification flow; iOS does not run the Android app’s periodic worker.
- Xcode compilation, simulator review, Apple signing, and App Store submission must be completed on macOS. This project was authored in the Windows workspace, where Xcode is unavailable.
