# ElimuBora parent app

The Android and iPhone app for parents. It uses the same server as the website (`/api/parent/...`), so
there is nothing extra to run on the server.

Parents can:
- sign in with a code sent to their phone, and choose a school if they have children at more than one;
- see each child's fee balance and statement;
- pay fees with an M-Pesa PIN prompt, with the result shown in the app;
- read published report cards and attendance;
- check and top up pocket money;
- see receipts and school notices.

Sign-in is kept in the phone's Keychain (iPhone) or Keystore (Android) through `expo-secure-store`.

## Run it on your computer

```bash
cd mobile
npm install
npx expo start            # then press "a" for the Android emulator, or scan the QR code with Expo Go
```

When `expo.extra.apiUrl` in `app.json` is empty, the app talks to a dev API on port 8100 of your computer.
The Android emulator reaches it at `10.0.2.2`. A real phone needs the computer's network address, for example
`"apiUrl": "http://192.168.1.20:8100"`. Add that address to `ELIMU_CORS_ORIGINS` only if you open the web preview
(`npx expo start --web`), which is for testing only.

Checks, the same ones CI runs:

```bash
npm run typecheck
npx expo export --platform android --output-dir /tmp/mobile-dist
```

## Before the first store release

1. **Server address.** Set `expo.extra.apiUrl` in `app.json` to the live site, e.g. `"https://app.your-domain.co.ke"`.
   It must be `https`.
2. **Icons and splash screen.** The files in `assets/` are Expo's placeholders. Replace `icon.png` (1024×1024),
   the three `android-icon-*.png` files and `splash-icon.png` with the ElimuBora logo on Roman red (`#a3172c`).
3. **App IDs.** `com.avinaya.elimubora` is set for both stores. It can't be changed after the first release.
4. **Accounts** (Avinaya's own):
   - Google Play Console: one-off USD 25. A new personal account must run a closed test with at least
     12 testers for 14 days before it can publish; an organisation account (it needs a D-U-N-S number) doesn't.
   - Apple Developer Program: USD 99 a year. Enrol as an organisation so the store shows Avinaya as the seller.
   - Expo account (free) for the cloud builds.
5. **Store listing.** Use the privacy policy at `https://<your site>/privacy`. Data safety / privacy answers:
   - The app collects: phone number, the children's names, and their school fee, attendance and results records.
   - None of it is used for ads, and none of it is shared beyond the school.
   - It is encrypted in transit.
   - Parents can ask the school to delete it.
   - Payments go through M-Pesa on the parent's own phone; the app never sees the PIN.

## Build and publish

```bash
npm install -g eas-cli
eas login
eas build --profile preview --platform android     # an APK to install on test phones
eas build --profile production --platform all      # store builds (Android .aab, iPhone .ipa)
eas submit --platform android                      # upload to Google Play
eas submit --platform ios                          # upload to App Store Connect
```

EAS creates and keeps the signing keys. Download a copy of the Android upload key from the Expo website and
store it with your other secrets. Losing it makes updates harder.

For small fixes that change only the app's code, `eas update` ships them without a new store review. Anything
that adds a native package needs a new build.
