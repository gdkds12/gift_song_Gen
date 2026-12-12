import { defineConfig } from "@apps-in-toss/web-framework/config";

export default defineConfig({
  // 앱인토스 콘솔에 등록한 앱 이름과 같아야 업로드됩니다. backend/.env 의 TOSS_APP_NAME 과도 맞춰 주세요.
  appName: "gift-song",
  permissions: [{ name: "clipboard", access: "write" }],
  navigationBar: { withBackButton: true, withHomeButton: true, withTitle: true },
  webView: { allowsInlineMediaPlayback: true, mediaPlaybackRequiresUserAction: true },
  webBundleDir: "dist",
});
