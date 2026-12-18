/*
 * Synthetic sound through the exam page's speech meter (exam_voice.js):
 *   node tests/js/voice_sim.js <path to exam_voice.js>  ->  JSON of 2-second windows
 * quiet room, loud fan (white noise), mains hum (100 Hz + harmonics), a clap,
 * and speech (pitch ~140 Hz, vowel formants, ~4 syllables a second with gaps).
 * Used by tests/test_voice.py to calibrate services/voice_judge.py.
 */
const V = require(process.argv[2]);
const SR = 48000, N = 1024, FRAME_STEP = SR / 10;   // one analysed frame per 100 ms
let seed = 7; const rnd = () => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed / 0x7fffffff * 2 - 1; };
const hann = Array.from({ length: N }, (_, i) => 0.5 - 0.5 * Math.cos(2 * Math.PI * i / (N - 1)));
// Precomputed twiddles for a plain DFT of the bins we need
const bins = N / 2, cosT = [], sinT = [];
for (let k = 0; k < bins; k++) { cosT.push(new Float32Array(N)); sinT.push(new Float32Array(N));
  for (let n = 0; n < N; n++) { cosT[k][n] = Math.cos(2 * Math.PI * k * n / N); sinT[k][n] = Math.sin(2 * Math.PI * k * n / N); } }
function spectrum(x) {
  const db = new Float32Array(bins);
  for (let k = 0; k < bins; k++) { let re = 0, im = 0;
    for (let n = 0; n < N; n++) { const v = x[n] * hann[n]; re += v * cosT[k][n]; im -= v * sinT[k][n]; }
    db[k] = 20 * Math.log10(Math.hypot(re, im) / N + 1e-12); }
  return db;
}
// Generators: t0 = start time (s) of the frame
const gens = {
  quiet: t0 => i => 0.001 * rnd(),
  fan:   t0 => i => 0.05 * rnd(),
  hum:   t0 => i => { const t = t0 + i / SR; return 0.05 * (Math.sin(2*Math.PI*100*t) + 0.5*Math.sin(2*Math.PI*200*t) + 0.3*Math.sin(2*Math.PI*300*t)) + 0.001 * rnd(); },
  speech: t0 => i => { const t = t0 + i / SR;
    const syll = Math.max(0, Math.sin(2 * Math.PI * 4 * t));            // ~4 syllables a second, silent gaps
    const f0 = 140 + 20 * Math.sin(2 * Math.PI * 1.3 * t0);   // pitch drifts between frames, steady within one
    let v = 0; for (let h = 1; h <= 25; h++) { const f = f0 * h;
      const formant = Math.exp(-((f - 700) ** 2) / (2 * 250 ** 2)) + 0.7 * Math.exp(-((f - 1700) ** 2) / (2 * 300 ** 2)) + 0.3 * Math.exp(-((f - 2600) ** 2) / (2 * 300 ** 2));
      v += formant * Math.sin(2 * Math.PI * f * t) / h ** 0.3; }
    return 0.05 * syll * v + 0.001 * rnd(); },
  clap:  t0 => i => (t0 < 0.15 ? 0.3 * rnd() : 0.001 * rnd()),
};
function run(plan) {      // plan: [[gen, seconds], ...] -> windows
  const meter = new V.Meter(); const out = []; let t = 0;
  for (const [name, secs] of plan) {
    const start = t;
    for (let f = 0; f < secs * 10; f++) {
      const g = gens[name](t - start); const x = new Float32Array(N); for (let i = 0; i < N; i++) x[i] = g(i);
      const w = meter.push(V.frameFeatures(spectrum(x), SR, N)); if (w) out.push(Object.assign({ src: name }, w));
      t += 0.1;
    }
  }
  return out;
}
const result = {
  speech: run([['quiet', 10], ['speech', 10]]).filter(w => w.src === 'speech'),
  fan: run([['quiet', 10], ['fan', 6]]).filter(w => w.src === 'fan'),
  hum: run([['quiet', 10], ['hum', 6]]).filter(w => w.src === 'hum'),
  clap: run([['quiet', 10], ['clap', 2], ['quiet', 4]]).slice(5),
  quiet: run([['quiet', 16]]).slice(5),
};
console.log(JSON.stringify(result));
