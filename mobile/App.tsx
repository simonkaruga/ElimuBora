import { StatusBar } from "expo-status-bar";
import { useEffect, useState } from "react";
import { SafeAreaView, View } from "react-native";
import { loadToken, whenSignedOut } from "./src/api";
import { Home } from "./src/Home";
import { SignIn } from "./src/SignIn";
import { c } from "./src/theme";
import { Loading } from "./src/ui";

export default function App() {
  const [state, setState] = useState<"loading" | "in" | "out">("loading");
  useEffect(() => {
    whenSignedOut(() => setState("out"));
    loadToken().then((t) => setState(t ? "in" : "out"));
  }, []);
  return (
    <SafeAreaView style={{ flex: 1, backgroundColor: c.bg }}>
      <StatusBar style="dark" />
      {state === "loading" ? <View style={{ flex: 1, justifyContent: "center" }}><Loading /></View> :
        state === "in" ? <Home onSignedOut={() => setState("out")} /> : <SignIn onSignedIn={() => setState("in")} />}
    </SafeAreaView>
  );
}
