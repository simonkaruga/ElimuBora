# ElimuBora parent app

The Android and iPhone app for parents. It uses the same server as the website (`/api/parent/...`), so
there is nothing extra to run on the server.

Parents can:
- sign in with a code sent to their phone, and choose a school if they have children at more than one;
- see each child's fee balance and statement;
- pay fees with an M-Pesa PIN prompt, with the result shown in the app;
- read published report cards, homework and quiz results, the timetable and attendance;
- check and top up pocket money, and see the school bus (where it is and when the child got on and off);
- see receipts and school notices;
- get a notification for receipts, absences, new homework, bus check-ins, pocket money and notices. Tapping one opens the right screen.

Tabs follow the school's plan, as on the website (no homework tab on a plan without it).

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

To run the real Android app on the emulator (needs the Android SDK and Java 17 or newer):

```bash
npx expo prebuild --platform android      # generates android/ (never committed)
cd android && ./gradlew assembleDebug -PreactNativeArchitectures=x86_64
adb install app/build/outputs/apk/debug/app-debug.apk && npx expo start
```

## Before the first store release

1. **Server address.** Set `expo.extra.apiUrl` in `app.json` to the live site, e.g. `"https://app.your-domain.co.ke"`,
   or pass `API_URL=...` to the build. It must be `https`: a production build without it stops with an error, so a
   store app can never point at a developer's computer.
2. **Icons.** `assets/` holds ElimuBora's icons, made from the ElimuBora logo (the open book with the golden sun). `scripts/make-icons.sh` draws a school's own icons into another folder and never writes to `assets/`.
   Swap them for a designer's logo whenever you like. Keep the sizes: `icon.png` 1024×1024 with no transparency;
   the Android foreground inside the middle two thirds.
3. **App IDs.** `com.avinaya.elimubora` is set for both stores. It can't be changed after the first release.
4. **Accounts** (Avinaya's own):
   - Google Play Console: one-off USD 25. A new personal account must run a closed test with at least
     12 testers for 14 days before it can publish; an organisation account (it needs a D-U-N-S number) doesn't.
   - Apple Developer Program: USD 99 a year. Enrol as an organisation so the store shows Avinaya Solutions Ltd as the seller.
   - Expo account (free) for the cloud builds.
5. **Store listing.** Use the privacy policy at `https://<your site>/privacy`. Data safety / privacy answers:
   - The app collects: phone number, the children's names, and their school fee, attendance and results records.
   - None of it is used for ads, and none of it is shared beyond the school.
   - It is encrypted in transit.
   - It also keeps a notification token for the phone, used only to send that parent's school alerts.
   - Parents can ask for deletion. Give Google the account-deletion link `https://<your site>/privacy#delete`;
     the app links to it too ("Privacy and deleting your account"). That page promises removal within 30 days, so
     on the server run `python -m app.manage close-parent --phone 07..` (`--undo` reopens it).
   - Payments go through M-Pesa on the parent's own phone; the app never sees the PIN.
6. **Listing text.** Short description: "Fees, receipts, results, homework and school news for parents."
   Category: Education. Content rating: everyone; no ads; target audience: adults (parents), not children.

## Push notifications

The server sends through Expo's push service, which passes them on to Google and Apple. The server itself holds no
Google or Apple keys. One-off set-up:

1. Run `eas init` in this folder. It creates the Expo project and writes its id into `app.json`
   (`extra.eas.projectId`). Until then the app quietly skips push and parents still get SMS.
2. **Android:** create a Firebase project.
   - Add an Android app with package `com.avinaya.elimubora`.
   - Download `google-services.json`, put it in this folder and add `"googleServicesFile": "./google-services.json"` under `android` in `app.json`.
   - Upload the FCM V1 service-account key with `eas credentials`.
3. **iPhone:** `eas build` creates the push key with your Apple account when asked.
4. Test on a real phone: sign in, then record a cash payment for the child on the website. The receipt arrives as a notification within a few seconds. The worker must be running.

Phones that remove the app are forgotten on the next push. Signing out removes the phone at once.

## A school's own app

The same code builds an app in a school's own name, colour and icon. A parent who also has children at another
school goes straight into this one.

```bash
scripts/make-icons.sh "#1d4ed8" brands/baraka           # the school's colour; or put a designer's icons there
SCHOOL_APP_NAME="Baraka Academy" SCHOOL_APP_ID=com.avinaya.baraka SCHOOL_BRAND="#1d4ed8" \
SCHOOL_TENANT_ID=12 SCHOOL_ASSETS=brands/baraka API_URL=https://app.your-domain.co.ke \
EAS_PROJECT_ID=<that app's Expo project id> eas build --profile production --platform all
```

What each setting is:
- `SCHOOL_TENANT_ID` is the school's id in the partner portal.
- Each school app is a separate store listing. Avinaya can publish it in its own store accounts, or under the school's accounts if it wants its own name as the seller.
- `npx expo config --type public` with the same settings shows what the build will use.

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
