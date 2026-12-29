// Cuts one audio stream into spoken clips. Runs in the browser's audio thread.
// A clip ends after 0.7 seconds of quiet, or at 14 seconds.
class Clipper extends AudioWorkletProcessor {
  constructor() {
    super();
    this.clip = [];
    this.before = [];
    this.length = 0;
    this.quiet = 0;
    this.noise = 0.004;
    this.port.onmessage = () => this.finish();
  }

  finish() {
    if (this.length > sampleRate * 0.4) {
      const out = new Int16Array(this.length);
      let at = 0;
      for (const block of this.clip) for (const x of block) out[at++] = Math.max(-1, Math.min(1, x)) * 32767;
      this.port.postMessage(out.buffer, [out.buffer]);
    }
    this.clip = [];
    this.length = 0;
    this.quiet = 0;
  }

  process([input]) {
    if (!input.length) return true;
    const block = new Float32Array(input[0].length);
    for (const channel of input) for (let i = 0; i < block.length; i++) block[i] += channel[i] / input.length;
    let sum = 0;
    for (const x of block) sum += x * x;
    const level = Math.sqrt(sum / block.length);
    const speaking = level > Math.max(0.006, this.noise * 3);
    if (!speaking) this.noise = this.noise * 0.995 + level * 0.005;

    if (!this.length && !speaking) {
      this.before.push(block);                       // keep 0.25 s so first sounds aren't lost
      if (this.before.length * block.length > sampleRate / 4) this.before.shift();
      return true;
    }
    if (!this.length) {
      this.clip = this.before;
      this.length = this.clip.reduce((n, b) => n + b.length, 0);
      this.before = [];
    }
    this.clip.push(block);
    this.length += block.length;
    this.quiet = speaking ? 0 : this.quiet + block.length;
    if (this.quiet > sampleRate * 0.7 || this.length > sampleRate * 14) this.finish();
    return true;
  }
}
registerProcessor('clipper', Clipper);
