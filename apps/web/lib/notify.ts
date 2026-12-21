export type NotificationPrefs = { notifications_enabled: boolean; notification_sound: boolean };

/** Bunyi pendek via WebAudio (tanpa file aset). Diabaikan bila browser memblokir autoplay. */
export function playBeep() {
  try {
    const AudioCtor = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtor) return;
    const context = new AudioCtor();
    const oscillator = context.createOscillator();
    const gain = context.createGain();
    oscillator.type = "sine";
    oscillator.frequency.value = 880;
    gain.gain.setValueAtTime(0.0001, context.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.08, context.currentTime + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, context.currentTime + 0.3);
    oscillator.connect(gain).connect(context.destination);
    oscillator.start();
    oscillator.stop(context.currentTime + 0.32);
  } catch {
    // audio tidak tersedia / diblokir
  }
}

export function notifyTerminalJob(title: string, body: string, prefs: NotificationPrefs) {
  if (!prefs.notifications_enabled) return;
  if (prefs.notification_sound) playBeep();
  if (typeof Notification !== "undefined" && Notification.permission === "granted" && document.hidden) {
    try { new Notification(title, { body }); } catch { /* abaikan */ }
  }
}
