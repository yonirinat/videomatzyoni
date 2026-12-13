// Samples Motion's (motion.dev) spring physics into lookup tables that a seekable GSAP timeline
// uses as eases. Printed as JSON: { name: { visualDuration, bounce, durationSec, samples[61] } }.
import { spring } from "motion";

const presets = {
  card:  { visualDuration: 0.45, bounce: 0.22 },  // cards, tiles, panels landing
  pop:   { visualDuration: 0.35, bounce: 0.38 },  // icons, tags, bullet dots, badges
  price: { visualDuration: 0.5,  bounce: 0.18 },  // a number settling after a count-up
  soft:  { visualDuration: 0.6,  bounce: 0.08 },  // large type and photos: almost no overshoot
};
const out = {};
for (const [name, opts] of Object.entries(presets)) {
  const gen = spring({ keyframes: [0, 1], ...opts });
  let dur = gen.calculatedDuration; // ms
  if (!dur) { let t = 0; while (!gen.next(t).done && t < 5000) t += 10; dur = t; }
  const N = 60, samples = [];
  for (let i = 0; i <= N; i++) samples.push(+gen.next((dur * i) / N).value.toFixed(4));
  samples[N] = 1;
  out[name] = { ...opts, durationSec: +(dur / 1000).toFixed(3), samples };
}
console.log(JSON.stringify(out));
