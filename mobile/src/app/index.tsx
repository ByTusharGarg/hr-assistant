import { Redirect } from "expo-router";
import { ActivityIndicator, View } from "react-native";
import { useSession } from "@/lib/session";
import { useColors } from "@/theme";

/** Send people to sign-in or to their home screen. */
export default function Index() {
  const { state } = useSession();
  const c = useColors();
  if (state.status === "loading") {
    return (
      <View style={{ flex: 1, alignItems: "center", justifyContent: "center", backgroundColor: c.paper }}>
        <ActivityIndicator color={c.carbon} />
      </View>
    );
  }
  return <Redirect href={state.status === "signedIn" ? "/home" : "/login"} />;
}
