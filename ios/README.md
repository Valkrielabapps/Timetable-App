# Rivelle for iOS

This is the native iPhone and iPad companion to the Android app. It connects to the existing Rivelle API at `https://rivelletimetables.com/api/`.

## Open and run

1. Open `Rivelle.xcodeproj` in Xcode on a Mac.
2. Select the **Rivelle** scheme and an iOS 17 or later simulator, or connect an iPhone.
3. In the app target’s **Signing & Capabilities**, choose your Apple development team. The current bundle identifier is `com.rivelle.timetable`; change it if that identifier is already registered.
4. Run the app and sign in with an existing Rivelle email and password.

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
