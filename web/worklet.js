// Runs on the audio thread: turns float samples into 20 ms Int16 PCM frames.
class PcmSender extends AudioWorkletProcessor {
  constructor() {
    super();
    this.size = Math.round(sampleRate / 50); // 20 ms
    this.buf = new Int16Array(this.size);
    this.n = 0;
    this.sum = 0;
  }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    for (let i = 0; i < ch.length; i++) {
      let s = ch[i];
      if (s > 1) s = 1; else if (s < -1) s = -1;
      this.buf[this.n++] = s < 0 ? s * 0x8000 : s * 0x7fff;
      this.sum += s * s;
      if (this.n === this.size) {
        const level = Math.sqrt(this.sum / this.size);
        this.port.postMessage({ pcm: this.buf.buffer, level }, [this.buf.buffer]);
        this.buf = new Int16Array(this.size);
        this.n = 0;
        this.sum = 0;
      }
    }
    return true;
  }
}
registerProcessor('pcm-sender', PcmSender);
