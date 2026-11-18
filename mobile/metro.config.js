// The chat reducer, SSE parser and quick actions are shared with the web app: they live in
// ../frontend/src/lib and are imported here as "@shared/…" (see tsconfig.json paths).
const path = require("path");
const { getDefaultConfig } = require("expo/metro-config");

const config = getDefaultConfig(__dirname);
config.watchFolders = [path.resolve(__dirname, "../frontend/src/lib")];
module.exports = config;
