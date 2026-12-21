import Constants from "expo-constants";
import * as Device from "expo-device";
import * as Notifications from "expo-notifications";
import { Platform } from "react-native";
import { api, Json } from "./api";

// Show school news even while the app is open.
Notifications.setNotificationHandler({
  handleNotification: async () => ({ shouldShowBanner: true, shouldShowList: true, shouldPlaySound: true, shouldSetBadge: false }),
});

let current: string | null = null;

/** Ask once for permission, then tell the server where to send this parent's news. Never throws: a phone
 * without push (an emulator, a refusal, no EAS project yet) still gets SMS. */
export async function registerForPush(): Promise<string | null> {
  try {
    if (Platform.OS === "web" || !Device.isDevice) return null;
    if (Platform.OS === "android") {
      await Notifications.setNotificationChannelAsync("default", {
        name: "School news", importance: Notifications.AndroidImportance.HIGH, lightColor: "#a3172c",
      });
    }
    let { status } = await Notifications.getPermissionsAsync();
    if (status !== "granted") status = (await Notifications.requestPermissionsAsync()).status;
    if (status !== "granted") return null;
    const projectId = Constants.expoConfig?.extra?.eas?.projectId ?? Constants.easConfig?.projectId;
    if (!projectId) return null; // set by `eas init`; see mobile/README.md
    const token = (await Notifications.getExpoPushTokenAsync({ projectId })).data;
    await api("/parent/push", { body: { token, platform: Platform.OS } });
    current = token;
    return token;
  } catch {
    return null;
  }
}

/** On sign-out, so this phone stops getting the parent's news. Must run while still signed in. */
export async function unregisterPush() {
  if (!current) return;
  await api("/parent/push/remove", { body: { token: current, platform: Platform.OS } }).catch(() => undefined);
  current = null;
}

/** Where a tapped notification should take the parent: { learner_id?, screen? }. */
export function onNotificationTap(go: (data: Json) => void): () => void {
  if (Platform.OS === "web") return () => undefined;
  const last = Notifications.getLastNotificationResponse();
  if (last) go(last.notification.request.content.data as Json);
  const sub = Notifications.addNotificationResponseReceivedListener((r) => go(r.notification.request.content.data as Json));
  return () => sub.remove();
}
