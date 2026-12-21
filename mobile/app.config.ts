import { ConfigContext, ExpoConfig } from "expo/config";

/* One app for every school (ElimuBora), or a school's own app, chosen when it is built:

     SCHOOL_APP_NAME="Baraka Academy" SCHOOL_APP_ID=com.avinaya.baraka SCHOOL_BRAND="#1d4ed8" \
     SCHOOL_TENANT_ID=12 SCHOOL_ASSETS=brands/baraka API_URL=https://app.example.co.ke eas build ...

   Nothing set: the ElimuBora app as in app.json. scripts/make-icons.sh draws a school's icons. */
export default ({ config }: ConfigContext): ExpoConfig => {
  const e = process.env;
  const brand = e.SCHOOL_BRAND || "#a3172c";
  const assets = e.SCHOOL_ASSETS ? `./${e.SCHOOL_ASSETS.replace(/^\.\//, "")}` : "./assets";
  // A store build must talk to the live server over HTTPS: without it every parent's app would point at a
  // developer's computer. Stop the build instead.
  if (e.EAS_BUILD_PROFILE === "production" && !/^https:\/\//.test(e.API_URL || config.extra?.apiUrl || "")) {
    throw new Error("Set API_URL to the live server (https://...) for a production build.");
  }
  const id = e.SCHOOL_APP_ID || config.android?.package || "com.avinaya.elimubora";
  return {
    ...config,
    name: e.SCHOOL_APP_NAME || config.name || "ElimuBora",
    slug: e.SCHOOL_APP_SLUG || config.slug || "elimubora-parent",
    icon: `${assets}/icon.png`,
    ios: { ...config.ios, bundleIdentifier: id },
    android: {
      ...config.android,
      package: id,
      adaptiveIcon: {
        ...config.android?.adaptiveIcon,
        backgroundColor: brand,
        foregroundImage: `${assets}/android-icon-foreground.png`,
        backgroundImage: `${assets}/android-icon-background.png`,
        monochromeImage: `${assets}/android-icon-monochrome.png`,
      },
    },
    web: { ...config.web, favicon: `${assets}/favicon.png` },
    plugins: [...(config.plugins || []),
      ["expo-splash-screen", { image: `${assets}/splash-icon.png`, imageWidth: 200, resizeMode: "contain", backgroundColor: brand }],
      ["expo-notifications", { color: brand, icon: `${assets}/android-icon-monochrome.png` }]],
    extra: {
      ...config.extra,
      apiUrl: e.API_URL || config.extra?.apiUrl || "",
      brand,
      schoolName: e.SCHOOL_APP_NAME || null,
      tenantId: e.SCHOOL_TENANT_ID ? Number(e.SCHOOL_TENANT_ID) : null,
      ...(e.EAS_PROJECT_ID ? { eas: { projectId: e.EAS_PROJECT_ID } } : {}),
    },
  };
};
