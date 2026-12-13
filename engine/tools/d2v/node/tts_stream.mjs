// Gemini TTS for one voiceover clip (streamed), saved as one WAV.
//
//   node tts_stream.mjs --text-file clip.txt --out raw.wav [--model gemini-3.8-flash-lite-tts]
//                       [--voice Sadaltager] [--temperature 1]
//
// The text file holds the transcript, with optional inline vocal tags in English
// (<cheer>, <laugh>, <short pause>, <breath>...). It is sent as "## Transcript:\n<text>".
// Every streamed chunk is joined into a single WAV whose header uses the decoded byte length.
// Reads the key from GEMINI_API_KEY (or GOOGLE_API_KEY); never prints or stores it.
// Runs from the doc-to-video runtime cache so @google/genai and mime resolve there.
import { GoogleGenAI } from '@google/genai';
import mime from 'mime';
import { readFileSync, writeFileSync } from 'fs';

const args = Object.fromEntries(
  process.argv.slice(2).reduce((acc, v, i, all) => (v.startsWith('--') ? [...acc, [v.slice(2), all[i + 1]]] : acc), []),
);
const text = readFileSync(args['text-file'], 'utf8').trim();
const outPath = args.out;
const model = args.model || 'gemini-3.8-flash-lite-tts';
const voiceName = args.voice || 'Sadaltager';
const temperature = args.temperature !== undefined ? Number(args.temperature) : 1;
if (!text || !outPath) throw new Error('usage: --text-file <file> --out <wav>');

function parseMimeType(mimeType) {
  const [fileType, ...params] = mimeType.split(';').map((s) => s.trim());
  const [, format] = fileType.split('/');
  const options = { numChannels: 1, sampleRate: 24000, bitsPerSample: 16 };
  if (format && format.toUpperCase().startsWith('L')) {
    const bits = parseInt(format.slice(1), 10);
    if (!isNaN(bits)) options.bitsPerSample = bits;
  }
  for (const param of params) {
    const [key, value] = param.split('=').map((s) => s.trim());
    if (key === 'rate') options.sampleRate = parseInt(value, 10);
  }
  return options;
}

function createWavHeader(dataLength, { numChannels, sampleRate, bitsPerSample }) {
  const byteRate = (sampleRate * numChannels * bitsPerSample) / 8;
  const blockAlign = (numChannels * bitsPerSample) / 8;
  const b = Buffer.alloc(44);
  b.write('RIFF', 0); b.writeUInt32LE(36 + dataLength, 4); b.write('WAVE', 8);
  b.write('fmt ', 12); b.writeUInt32LE(16, 16); b.writeUInt16LE(1, 20); b.writeUInt16LE(numChannels, 22);
  b.writeUInt32LE(sampleRate, 24); b.writeUInt32LE(byteRate, 28); b.writeUInt16LE(blockAlign, 32);
  b.writeUInt16LE(bitsPerSample, 34); b.write('data', 36); b.writeUInt32LE(dataLength, 40);
  return b;
}

// PCM payload of a streamed chunk: raw L16 as-is, or the 'data' chunk of a full WAV
function pcmOf(buf, mimeType) {
  if (mime.getExtension(mimeType || '') === 'wav' || buf.slice(0, 4).toString() === 'RIFF') {
    let o = 12;
    let fmt = null;
    while (o + 8 <= buf.length) {
      const id = buf.slice(o, o + 4).toString();
      const size = buf.readUInt32LE(o + 4);
      if (id === 'fmt ') fmt = { numChannels: buf.readUInt16LE(o + 10), sampleRate: buf.readUInt32LE(o + 12), bitsPerSample: buf.readUInt16LE(o + 22) };
      if (id === 'data') return { pcm: buf.slice(o + 8, o + 8 + size), fmt };
      o += 8 + size;
    }
  }
  return { pcm: buf, fmt: parseMimeType(mimeType || 'audio/L16;rate=24000') };
}

async function main() {
  const apiKey = process.env.GEMINI_API_KEY || process.env.GOOGLE_API_KEY;
  if (!apiKey) throw new Error('GEMINI_API_KEY is not set');
  // speechConfig exists only in the v1beta GenerationConfig: without apiVersion the request is rejected
  const ai = new GoogleGenAI({ apiKey, apiVersion: 'v1beta' });
  const config = {
    temperature,
    responseModalities: ['audio'],
    // a cloned / custom voice from AI Studio has an id like "voice_hh16b63mywrt" and goes in voiceConfig.voice;
    // prebuilt voices (Sadaltager, Puck...) go in prebuiltVoiceConfig
    speechConfig: { voiceConfig: voiceName.startsWith('voice_') ? { voice: voiceName } : { prebuiltVoiceConfig: { voiceName } } },
  };
  const contents = [{ role: 'user', parts: [{ text: `## Transcript:\n${text}` }] }];
  const response = await ai.models.generateContentStream({ model, config, contents });
  const parts = [];
  let fmt = null;
  for await (const chunk of response) {
    const part = chunk.candidates?.[0]?.content?.parts?.[0];
    if (!part?.inlineData) continue;
    const got = pcmOf(Buffer.from(part.inlineData.data || '', 'base64'), part.inlineData.mimeType);
    fmt = fmt || got.fmt;
    parts.push(got.pcm);
  }
  if (!parts.length) throw new Error('no audio returned');
  const pcm = Buffer.concat(parts);
  writeFileSync(outPath, Buffer.concat([createWavHeader(pcm.length, fmt), pcm]));
  console.log(`${parts.length} chunk(s), ${(pcm.length / ((fmt.sampleRate * fmt.bitsPerSample) / 8)).toFixed(2)} s -> ${outPath}`);
}

main().catch((e) => { console.error(String(e?.message || e).slice(0, 600)); process.exit(1); });
