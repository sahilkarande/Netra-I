/*
 * Speech features for the exam page (only when the exam turns voice
 * detection on). No audio is recorded or sent: every 2 seconds four numbers
 * describing the sound go to the server, which decides whether someone is
 * talking (backend/services/voice_judge.py).
 *
 * Per 100 ms frame, from the analyser's spectrum (dB per bin):
 *   level      total power 80-8000 Hz, in dB
 *   bandRatio  share of that power in the speech band 300-3400 Hz
 *   flatness   spectral flatness in the speech band (0 tonal .. 1 noise)
 * Per 2 s window:
 *   voiced     share of frames with speech-like spectrum, well above the floor
 *   mod        standard deviation of frame level (syllables rise and fall)
 *   snr        mean frame level above the room's background floor
 *   peak       loudest frame above the floor
 * The floor is the 20th percentile of frame levels over the last 30 s, so a
 * noisy hall raises the bar instead of flagging everyone.
 */
(function (root) {
  'use strict';

  var FRAME_MS = 100;
  var WINDOW_FRAMES = 20;          // 2 s
  var FLOOR_FRAMES = 300;          // 30 s of history for the background floor
  var VOICED = { aboveFloor: 8, bandRatio: 0.55, flatness: 0.4 };

  /* One spectrum -> {level, bandRatio, flatness}. db: Float32Array of dB per bin. */
  function frameFeatures(db, sampleRate, fftSize) {
    var hz = sampleRate / fftSize;
    var total = 0, band = 0, logSum = 0, n = 0;
    for (var i = 1; i < db.length; i++) {
      var f = i * hz;
      if (f < 80 || f > 8000) continue;
      var v = db[i];
      if (!isFinite(v)) v = -140;
      var p = Math.pow(10, v / 10);
      total += p;
      if (f >= 300 && f <= 3400) {
        band += p;
        logSum += Math.log(p + 1e-20);
        n++;
      }
    }
    var level = 10 * Math.log10(total + 1e-20);
    var mean = n ? band / n : 0;
    var flatness = n && mean > 0 ? Math.exp(logSum / n) / mean : 1;
    return { level: level, bandRatio: total > 0 ? band / total : 0, flatness: Math.min(1, flatness) };
  }

  function percentile(arr, q) {
    if (!arr.length) return -Infinity;
    var s = arr.slice().sort(function (a, b) { return a - b; });
    return s[Math.min(s.length - 1, Math.floor(q * s.length))];
  }

  /* Collects frames and returns a window summary every WINDOW_FRAMES frames. */
  function Meter() {
    this.history = [];             // frame levels for the floor
    this.frames = [];
  }
  Meter.prototype.push = function (fr) {
    this.history.push(fr.level);
    if (this.history.length > FLOOR_FRAMES) this.history.shift();
    this.frames.push(fr);
    if (this.frames.length < WINDOW_FRAMES) return null;

    var floor = percentile(this.history, 0.2);
    var frames = this.frames;
    this.frames = [];
    var voiced = 0, sum = 0, sq = 0, peak = -Infinity;
    frames.forEach(function (f) {
      if (f.level - floor >= VOICED.aboveFloor && f.bandRatio >= VOICED.bandRatio && f.flatness <= VOICED.flatness) voiced++;
      sum += f.level; sq += f.level * f.level;
      if (f.level > peak) peak = f.level;
    });
    var mean = sum / frames.length;
    var sd = Math.sqrt(Math.max(0, sq / frames.length - mean * mean));
    var r = function (x) { return Math.round(x * 100) / 100; };
    return { voiced: r(voiced / frames.length), mod: r(sd), snr: r(mean - floor), peak: r(peak - floor) };
  };

  var api = { frameFeatures: frameFeatures, Meter: Meter, WINDOW_FRAMES: WINDOW_FRAMES };
  if (typeof module !== 'undefined' && module.exports) { module.exports = api; return; }

  /* Browser: start(stream, onWindow) -> stop() */
  api.start = function (stream, onWindow) {
    var Ctx = root.AudioContext || root.webkitAudioContext;
    var ctx = new Ctx();
    var src = ctx.createMediaStreamSource(stream);
    var an = ctx.createAnalyser();
    an.fftSize = 1024;
    an.smoothingTimeConstant = 0;
    src.connect(an);
    var buf = new Float32Array(an.frequencyBinCount);
    var meter = new Meter();
    var t = setInterval(function () {
      if (ctx.state === 'suspended' && ctx.resume) ctx.resume();
      an.getFloatFrequencyData(buf);
      var w = meter.push(frameFeatures(buf, ctx.sampleRate, an.fftSize));
      if (w) onWindow(w);
    }, FRAME_MS);
    return function stop() {
      clearInterval(t);
      try { src.disconnect(); ctx.close(); } catch (_) { }
    };
  };
  root.NxVoice = api;
})(typeof window !== 'undefined' ? window : this);
