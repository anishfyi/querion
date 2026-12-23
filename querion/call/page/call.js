"use strict";
const { Room, RoomEvent, Track } = LivekitClient;
const key = new URLSearchParams(location.search).get("k") || "";
const at = (id) => document.getElementById(id);
const [picture, before, status_, talk, mute] = ["picture", "before", "status", "talk", "mute"].map(at);
let room = null;

function say(words, wrong = false) {
  status_.textContent = words;
  status_.classList.toggle("wrong", wrong);
}

async function ask(path, body) {
  const got = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json", "X-Querion-Key": key }, body: JSON.stringify(body || {}) });
  const said = await got.json().catch(() => ({}));
  if (!got.ok) throw new Error(said.problem || "Querion didn't answer. Is it still running?");
  return said;
}

async function start() {
  talk.disabled = true;
  say("Asking for the microphone");
  try {
    const microphone = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    say("Connecting");
    const call = await ask("/join");
    room = new Room({ adaptiveStream: false, dynacast: false });
    room.on(RoomEvent.TrackSubscribed, shown);
    room.on(RoomEvent.Disconnected, over);
    await room.connect(call.url, call.token);
    await room.localParticipant.publishTrack(microphone.getAudioTracks()[0], { source: Track.Source.Microphone });
    await room.startAudio();
    await ask("/there", { call: call.call });
    before.hidden = true;
    mute.hidden = false;
    talk.textContent = "End the call";
    say("");
  } catch (error) {
    const refused = error && error.name === "NotAllowedError";
    if (room) await room.disconnect();
    over();
    say(refused ? "The browser didn't give the microphone. Allow it for this page, then start again." : error.message || String(error), true);
  }
  talk.disabled = false;
}

function shown(track) {
  const element = track.attach();
  element.playsInline = true;
  picture.append(element);
}

function over() {
  room = null;
  picture.querySelectorAll("video, audio").forEach((element) => element.remove());
  before.hidden = false;
  mute.hidden = true;
  mute.setAttribute("aria-pressed", "false");
  mute.textContent = "Mute";
  talk.textContent = "Start talking";
  say("");
}

talk.addEventListener("click", () => (room ? room.disconnect() : start()));
mute.addEventListener("click", async () => {
  const quiet = mute.getAttribute("aria-pressed") !== "true";
  await room.localParticipant.setMicrophoneEnabled(!quiet);
  mute.setAttribute("aria-pressed", String(quiet));
  mute.textContent = quiet ? "Unmute" : "Mute";
});
