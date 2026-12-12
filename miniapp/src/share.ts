import { Clipboard, Share } from "@apps-in-toss/web-framework";

import { APP_NAME } from "./api";

/** 토스 공유 시트 -> 브라우저 공유 -> 클립보드 순서로 시도합니다. 돌려주는 값은 사용자에게 보여 줄 안내 문구. */
export async function shareText(message: string): Promise<string> {
  try {
    await Share.sendMessage({ message });
    return "";
  } catch {
    // 토스 앱 밖이면 다음 방법
  }
  if (navigator.share) {
    try {
      await navigator.share({ text: message });
      return "";
    } catch {
      // 사용자가 닫았거나 지원 안 함
    }
  }
  return (await copyText(message)) ? "복사했어요. 카카오톡에 붙여 넣어 보내 주세요." : message;
}

export async function copyText(text: string): Promise<boolean> {
  try {
    await Clipboard.setText(text);
    return true;
  } catch {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      return false;
    }
  }
}

/** 미니앱을 여는 토스 공유 링크. 토스 앱 밖에서는 null. */
export async function tossLink(query: string): Promise<string | null> {
  try {
    return await Share.createLink({ path: `intoss://${APP_NAME}?${query}` });
  } catch {
    return null;
  }
}
