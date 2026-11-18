// The paperwork palette, the same tokens as the web app (frontend/src/app/globals.css).
import { useColorScheme } from "react-native";

export const light = {
  paper: "#F7F8FA",
  sheet: "#FFFFFF",
  ink: "#1C2340",
  inkSoft: "#5A6280",
  rule: "#DCE1EC",
  carbon: "#3049D8",
  carbonDeep: "#2234A8",
  carbonWash: "#EAEDFC",
  onCarbon: "#FFFFFF",
  stamp: "#1F7A4D",
  marigold: "#B97A00",
  marigoldWash: "#FFF4D6",
  redpen: "#B4372F",
  scrim: "rgba(28,35,64,0.45)",
};

export type Colors = typeof light;

export const dark: Colors = {
  paper: "#0F1424",
  sheet: "#171D33",
  ink: "#E6E9F2",
  inkSoft: "#9AA3C0",
  rule: "#2A3352",
  carbon: "#8195FF",
  carbonDeep: "#A7B4FF",
  carbonWash: "#1D2650",
  onCarbon: "#0F1424",
  stamp: "#4CC38A",
  marigold: "#F0B93A",
  marigoldWash: "#2E2610",
  redpen: "#FF7B70",
  scrim: "rgba(0,0,0,0.6)",
};

export function useColors(): Colors {
  return useColorScheme() === "dark" ? dark : light;
}

// One family, designed for legibility (the same as the web app).
export const font = {
  regular: "AtkinsonHyperlegibleNext_400Regular",
  medium: "AtkinsonHyperlegibleNext_500Medium",
  bold: "AtkinsonHyperlegibleNext_700Bold",
  heavy: "AtkinsonHyperlegibleNext_800ExtraBold",
};
