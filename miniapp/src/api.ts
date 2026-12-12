import { Environment } from "@apps-in-toss/web-framework";

export const API_BASE = (import.meta.env.VITE_API_BASE as string | undefined)?.replace(/\/$/, "") ?? "";
export const APP_NAME = (import.meta.env.VITE_TOSS_APP_NAME as string | undefined) ?? "gift-song";

/** 토스 앱 안에서는 Environment.deviceId, 브라우저(개발)에서는 localStorage에 둔 임의 ID */
function deviceId(): string {
  try {
    const id = Environment.deviceId;
    if (id) return id;
  } catch {
    // 토스 앱 밖(브라우저)에서는 브리지가 없어 실패함
  }
  const key = "gift-song-dev-device";
  let id = localStorage.getItem(key);
  if (!id) {
    id = `web-${crypto.randomUUID()}`;
    localStorage.setItem(key, id);
  }
  return id;
}

export type Me = {
  remaining: number;
  allowed: number;
  used: number;
  free_songs: number;
  bonus_songs: number;
  invite_code: string;
  invited: boolean;
  rewarded_invites: number;
  invite_reward_max: number;
  invite_bonus_songs: number;
  song_duration_s: number;
};

export type Song = {
  id: string;
  status: "pending" | "done" | "failed";
  title: string | null;
  lyrics: string | null;
  recipient_name: string;
  relationship: string;
  occasion: string;
  style: string;
  sender_name: string;
  gift_message: string;
  duration_s: number | null;
  created_at: number;
  audio_url: string | null;
  gift_url: string | null;
  error: string | null;
};

export type Gift = {
  title: string;
  lyrics: string;
  recipient_name: string;
  sender_name: string;
  gift_message: string;
  occasion: string;
  audio_url: string;
};

export type SongForm = {
  recipient_name: string;
  relationship: string;
  occasion: string;
  style: string;
  vocal: "female" | "male";
  story: string;
  sender_name: string;
  gift_message: string;
  consent: boolean;
};

export class ApiError extends Error {}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", "X-Device-Id": deviceId(), ...(init.headers ?? {}) },
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = typeof body.detail === "string" ? body.detail : "잠시 뒤에 다시 시도해 주세요.";
    throw new ApiError(detail);
  }
  return body as T;
}

export const api = {
  me: () => call<Me>("/api/me"),
  redeem: (code: string) => call<Me>("/api/invite/redeem", { method: "POST", body: JSON.stringify({ code }) }),
  createSong: (form: SongForm) =>
    call<{ song: Song; me: Me }>("/api/songs", { method: "POST", body: JSON.stringify(form) }),
  songs: () => call<{ songs: Song[] }>("/api/songs"),
  song: (id: string) => call<Song>(`/api/songs/${id}`),
  updateGift: (id: string, sender_name: string, gift_message: string) =>
    call<Song>(`/api/songs/${id}/gift`, { method: "PATCH", body: JSON.stringify({ sender_name, gift_message }) }),
  deleteSong: (id: string) => call<{ ok: boolean }>(`/api/songs/${id}`, { method: "DELETE" }),
  gift: (token: string) => call<Gift>(`/api/gifts/${token}`),
};
