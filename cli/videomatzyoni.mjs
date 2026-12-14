#!/usr/bin/env node
// videomatzyoni: installs the doc-to-video-comp skill, the humanizer skill it edits scripts with, and the engine;
// it also makes an avatar from a photo.
// No dependencies. Windows only (the engine tools call envs/<name>/Scripts/python.exe).
//
//   videomatzyoni doctor   [--engine <dir>]
//   videomatzyoni install  [--engine <dir>] [--only skill,tools,upstreams,envs,models] [--envs a,b]
//                          [--with sadtalker,ditto,latentsync16] [--skills-dir <dir>] [--force] [--dry-run]
//   videomatzyoni avatar   <photo> --provider gemini|local [--takes 2] [--style "..."] [--stage]
//   videomatzyoni where
//
// Nothing here stores, prints or sends a key. The install never overwrites an existing skill or tools folder
// unless --force is given.
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const PKG = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const CONFIG = path.join(os.homedir(), '.videomatzyoni.json');
const PLACEHOLDER = 'C:\\path\\to\\engine';
const STEPS = ['skill', 'tools', 'upstreams', 'envs', 'models'];

const readJson = (p, fallback) => { try { return JSON.parse(fs.readFileSync(p, 'utf8')); } catch { return fallback; } };
const facts = () => readJson(path.join(PKG, 'install', 'facts.json'), { envs: {}, upstreams: {} });
const manifest = () => readJson(path.join(PKG, 'install', 'manifest.json'), null);
const log = (s = '') => console.log(s);
const fail = (s) => { console.error('\n' + s); process.exit(1); };

export function parseArgs(argv) {
  const out = { _: [] };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (!a.startsWith('--')) { out._.push(a); continue; }
    const key = a.slice(2);
    const next = argv[i + 1];
    if (next === undefined || next.startsWith('--')) out[key] = true;
    else { out[key] = next; i++; }
  }
  return out;
}
const list = (v) => (typeof v === 'string' ? v.split(',').map((s) => s.trim()).filter(Boolean) : []);

function run(cmd, args, o = {}) {
  const shown = [cmd, ...args].map((x) => (/\s/.test(x) ? `"${x}"` : x)).join(' ');
  if (o.dry) { log('   would run: ' + shown); return { status: 0, stdout: '' }; }
  if (!o.quiet) log('   > ' + shown);
  const r = spawnSync(cmd, args, { cwd: o.cwd, encoding: 'utf8', stdio: o.capture ? 'pipe' : 'inherit', shell: false, env: o.env || process.env });
  if (r.error && !o.allowFail) fail(`Could not start "${cmd}": ${r.error.message}`);
  if (r.status !== 0 && !o.allowFail) fail(`This step failed (exit ${r.status}): ${shown}\nFix the cause and run the same command again. Finished steps are skipped.`);
  return r;
}
function probe(cmd, args) {
  const r = spawnSync(cmd, args, { encoding: 'utf8', stdio: 'pipe', shell: false });
  if (r.error || r.status !== 0) return null;
  return (r.stdout || r.stderr || '').trim().split(/\r?\n/)[0];
}

export function enginePath(args) {
  const fromConfig = readJson(CONFIG, {}).engine;
  return path.resolve(String(args.engine || fromConfig || path.join(os.homedir(), 'videomatzyoni-engine')));
}
const skillsDir = (args) => path.resolve(String(args['skills-dir'] || path.join(os.homedir(), '.claude', 'skills')));
const venvPy = (engine, env) => path.join(engine, 'envs', env, 'Scripts', 'python.exe');

function copyDir(src, dst, dry) {
  if (dry) { log(`   would copy ${src} -> ${dst}`); return; }
  fs.cpSync(src, dst, { recursive: true, filter: (p) => !/__pycache__|\.pyc$|\.bak/.test(p) });
}

// A Gemini key may sit in the process environment or in Windows' saved user variables. Only its presence is reported.
function geminiKeySet() {
  const names = ['GEMINI_API_KEY', 'GOOGLE_API_KEY'];
  if (names.some((n) => process.env[n])) return true;
  const r = spawnSync('reg', ['query', 'HKCU\\Environment'], { encoding: 'utf8', stdio: 'pipe' });
  return r.status === 0 && names.some((n) => new RegExp('^\\s*' + n + '\\s', 'mi').test(r.stdout || ''));
}

// ---------- doctor ----------
function doctor(args) {
  const engine = enginePath(args);
  const rows = [];
  const add = (name, ok, detail, need) => rows.push({ name, ok, detail, need });
  add('Windows', process.platform === 'win32', process.platform, 'the engine tools are written for Windows');
  add('Node 18+', Number(process.versions.node.split('.')[0]) >= 18, process.versions.node, '');
  const git = probe('git', ['--version']); add('git', !!git, git || 'not found', 'https://git-scm.com');
  const uv = probe('uv', ['--version']); add('uv', !!uv, uv || 'not found', 'https://docs.astral.sh/uv/ (it builds the Python environments)');
  const ff = probe('ffmpeg', ['-version']); add('ffmpeg', !!ff, ff ? ff.slice(0, 60) : 'not found', 'ffmpeg and ffprobe on PATH');
  const gpu = probe('nvidia-smi', ['--query-gpu=name,memory.total', '--format=csv,noheader']);
  const vram = gpu ? Number((gpu.match(/(\d+)\s*MiB/) || [])[1] || 0) : 0;
  add('NVIDIA GPU', !!gpu, gpu || 'nvidia-smi not found', 'an NVIDIA GPU with a current driver');
  if (gpu) add('VRAM 12 GB+', vram >= 12000, vram + ' MiB', 'the author runs it on 16 GB; less than 12 GB is untested');
  let free = null;
  try { const s = fs.statfsSync(fs.existsSync(engine) ? engine : path.dirname(engine)); free = Math.round((s.bavail * s.bsize) / 1073741824); } catch { /* older Node */ }
  if (free !== null) add('Disk', free >= 90, free + ' GB free where the engine goes', 'a full install took about 80 GB on the author\'s machine');
  add('Engine folder', true, fs.existsSync(path.join(engine, 'tools')) ? engine + ' (tools present)' : engine + ' (not installed yet)', '');
  for (const sk of SKILLS) {
    const skill = path.join(skillsDir(args), sk.name, 'SKILL.md');
    add('Skill ' + sk.name, true, fs.existsSync(skill) ? 'installed: ' + skill : 'not installed yet', '');
  }
  add('Gemini key (optional)', true, geminiKeySet() ? 'set' : 'not set: only the Gemini options need it', '');
  if (fs.existsSync(path.join(engine, 'envs'))) {
    const want = Object.keys(facts().envs);
    const have = want.filter((e) => fs.existsSync(venvPy(engine, e)));
    add('Environments', true, `${have.length} of ${want.length} built` + (have.length ? ': ' + have.join(', ') : ''), '');
  }
  log('videomatzyoni doctor\n');
  for (const r of rows) log(`${r.ok ? ' ok ' : 'MISS'}  ${r.name.padEnd(22)} ${r.detail}${r.ok || !r.need ? '' : '\n      needed: ' + r.need}`);
  const missing = rows.filter((r) => !r.ok);
  log(missing.length ? `\n${missing.length} thing(s) to fix before a full install.` : '\nReady.');
  return missing.length === 0;
}

// ---------- install ----------
// The skills this package installs. `engine: true` means the skill text holds the engine-path placeholder.
export const SKILLS = [{ name: 'doc-to-video-comp', engine: true }, { name: 'humanizer', engine: false }];

function stepSkill(ctx) {
  for (const sk of SKILLS) {
    const src = path.join(PKG, 'skill', sk.name);
    const dst = path.join(ctx.skills, sk.name);
    if (fs.existsSync(dst) && !ctx.force) { log(`   ${sk.name} already exists at ${dst}: left as it is (use --force to replace it)`); continue; }
    copyDir(src, dst, ctx.dry);
    if (ctx.dry) continue;
    if (!sk.engine) { log(`   ${sk.name} installed at ${dst}`); continue; }
    const stack = [dst];
    while (stack.length) {
      const d = stack.pop();
      for (const n of fs.readdirSync(d)) {
        const p = path.join(d, n);
        if (fs.statSync(p).isDirectory()) stack.push(p);
        else if (n.endsWith('.md')) {
          const t = fs.readFileSync(p, 'utf8');
          if (t.includes(PLACEHOLDER)) fs.writeFileSync(p, t.split(PLACEHOLDER).join(ctx.engine));
        }
      }
    }
    log(`   ${sk.name} installed at ${dst}, pointing to ${ctx.engine}`);
  }
}

function stepTools(ctx) {
  const dst = path.join(ctx.engine, 'tools');
  for (const d of ['inputs', 'work', 'out', 'logs', 'refs', 'envs', path.join('avatar', 'tools'), path.join('audio', 'tools')]) {
    if (ctx.dry) continue;
    fs.mkdirSync(path.join(ctx.engine, d), { recursive: true });
  }
  if (fs.existsSync(dst) && !ctx.force) { log(`   tools already exist at ${dst}: left as they are (use --force to replace them)`); return; }
  copyDir(path.join(PKG, 'engine', 'tools'), dst, ctx.dry);
  if (!ctx.dry) log(`   tools copied to ${dst}`);
}

function wanted(group, ctx) { return group === 'core' || ctx.withSet.has(group); }

function stepUpstreams(ctx) {
  const m = ctx.manifest;
  for (const [name, u] of Object.entries(facts().upstreams)) {
    const group = (m.upstreams[name] || {}).group || 'skip';
    if (!wanted(group, ctx)) continue;
    const dir = path.join(ctx.engine, ...u.path.split('/'));
    if (fs.existsSync(path.join(dir, '.git'))) { log(`   ${name}: already cloned`); continue; }
    log(`   ${name}: ${u.url} at ${u.commit.slice(0, 10)}`);
    run('git', ['clone', u.url, dir], ctx);
    run('git', ['-C', dir, 'checkout', '--quiet', u.commit], ctx);
    const patch = path.join(PKG, 'install', 'patches', name + '.patch');
    if (fs.existsSync(patch)) { log(`   ${name}: applying the author's patch`); run('git', ['-C', dir, 'apply', '--whitespace=nowarn', patch], ctx); }
  }
}

export function localRef(ref, engine) {
  // "-e file:///<ENGINE>/x", "name @ file:///<ENGINE>/x" or "name @ https://…" -> arguments for uv pip install
  const eng = engine.replace(/\\/g, '/');
  const local = (u) => path.normalize(u.replace('file:///<ENGINE>', eng));
  if (ref.startsWith('-e ')) return ['-e', local(ref.slice(3).trim())];
  const at = ref.split(' @ ')[1];
  if (!at) return null;
  return [at.startsWith('file:///<ENGINE>') ? local(at) : at.trim()];
}

function stepEnvs(ctx) {
  if (!probe('uv', ['--version'])) fail('uv is not installed. Install it from https://docs.astral.sh/uv/ and run this again.');
  const m = ctx.manifest;
  for (const [name, e] of Object.entries(facts().envs)) {
    const group = (m.envs[name] || {}).group || 'skip';
    if (ctx.envOnly.size ? !ctx.envOnly.has(name) : !wanted(group, ctx)) continue;
    const py = venvPy(ctx.engine, name);
    const lock = path.join(PKG, 'install', 'envs', name + '.txt');
    const done = path.join(ctx.engine, 'envs', name, '.videomatzyoni-ok');
    if (fs.existsSync(done)) { log(`   ${name}: already built`); continue; }
    log(`   ${name}: Python ${e.python}, ${e.packages} packages`);
    if (!fs.existsSync(py)) run('uv', ['venv', '--python', e.python.split('.').slice(0, 2).join('.'), path.join(ctx.engine, 'envs', name)], ctx);
    const lockText = fs.readFileSync(lock, 'utf8');
    const cuda = (lockText.match(/\+(cu\d+)/) || [])[1];
    const args = ['pip', 'install', '--python', py, '--no-deps', '-r', lock];
    if (cuda) args.push('--extra-index-url', 'https://download.pytorch.org/whl/' + cuda, '--index-strategy', 'unsafe-best-match');
    run('uv', args, ctx);
    for (const ref of e.local_refs || []) {
      const a = localRef(ref, ctx.engine);
      if (a) run('uv', ['pip', 'install', '--python', py, '--no-deps', ...a], ctx);
    }
    for (const post of (m.envs[name] || {}).post || []) run(py, post, ctx);
    if (!ctx.dry) fs.writeFileSync(done, new Date().toISOString() + '\n');
  }
}

export function hfCode(repo, files, localDir) {
  // huggingface_hub is already in the environments that need models. No local dir: the shared Hugging Face cache.
  const dir = localDir ? JSON.stringify(localDir) : 'None';
  return files && files.length
    ? `from huggingface_hub import hf_hub_download as d\nfor f in ${JSON.stringify(files)}:\n    print(d(${JSON.stringify(repo)}, f, local_dir=${dir}))`
    : `from huggingface_hub import snapshot_download as d\nprint(d(${JSON.stringify(repo)}, local_dir=${dir}))`;
}
function hfDownload(ctx, py, repo, files, localDir) {
  run(py, ['-I', '-c', hfCode(repo, files, localDir)], ctx);
}

function stepModels(ctx) {
  for (const item of ctx.manifest.models) {
    if (!wanted(item.group || 'core', ctx)) continue;
    const py = venvPy(ctx.engine, item.env);
    if (!ctx.dry && !fs.existsSync(py)) { log(`   ${item.name}: skipped, the "${item.env}" environment is not built yet`); continue; }
    log(`   ${item.name}${item.size ? ' (' + item.size + ')' : ''}`);
    if (item.tool) run(py, ['-I', path.join(ctx.engine, 'tools', item.tool), ...(item.args || [])], ctx);
    else if (item.hf) {
      const dir = item.dir ? path.join(ctx.engine, ...item.dir.split('/')) : null;
      const check = item.check ? [item.check] : item.files;
      if (dir && check && check.every((f) => fs.existsSync(path.join(dir, ...f.split('/'))))) { log('      already there'); continue; }
      hfDownload(ctx, py, item.hf, item.files, dir);
    } else if (item.urls) {
      for (const [url, rel] of item.urls) {
        const dst = path.join(ctx.engine, ...rel.split('/'));
        if (fs.existsSync(dst)) { log('      already there: ' + rel); continue; }
        if (!ctx.dry) fs.mkdirSync(path.dirname(dst), { recursive: true });
        // download beside the target and rename at the end, so a broken download is never taken for a finished file
        run('curl', ['--location', '--fail', '--progress-bar', '-o', dst + '.part', url], ctx);
        if (!ctx.dry) fs.renameSync(dst + '.part', dst);
      }
    }
  }
}

function install(args) {
  const m = manifest();
  if (!m) fail('install/manifest.json is missing from this package.');
  const only = list(args.only);
  const bad = only.filter((s) => !STEPS.includes(s));
  if (bad.length) fail(`Unknown step: ${bad.join(', ')}. Steps: ${STEPS.join(', ')}`);
  const ctx = {
    engine: enginePath(args), skills: skillsDir(args), dry: !!args['dry-run'], force: !!args.force, manifest: m,
    withSet: new Set(list(args.with)), envOnly: new Set(list(args.envs)),
  };
  const steps = only.length ? STEPS.filter((s) => only.includes(s)) : STEPS;
  log(`videomatzyoni install${ctx.dry ? ' (dry run: nothing is changed)' : ''}\n   engine: ${ctx.engine}\n   skill:  ${path.join(ctx.skills, 'doc-to-video-comp')}\n   steps:  ${steps.join(', ')}\n`);
  if (!ctx.dry) fs.mkdirSync(ctx.engine, { recursive: true });
  const fn = { skill: stepSkill, tools: stepTools, upstreams: stepUpstreams, envs: stepEnvs, models: stepModels };
  for (const s of steps) { log(`[${s}]`); fn[s](ctx); }
  if (!ctx.dry) fs.writeFileSync(CONFIG, JSON.stringify({ engine: ctx.engine }, null, 1) + '\n');
  log(`\n${ctx.dry ? 'Dry run finished.' : 'Finished.'} Next: put your voice recording and your avatar picture in ${path.join(ctx.engine, 'inputs')}.\nNo avatar picture yet? Run: videomatzyoni avatar <your photo> --provider gemini   (or --provider local)`);
}

// ---------- avatar ----------
function avatar(args) {
  const engine = enginePath(args);
  const tool = path.join(engine, 'tools', 'avatar_make.py');
  if (!fs.existsSync(tool)) fail(`The engine tools are not installed at ${engine}. Run "videomatzyoni install" first, or pass --engine <dir>.`);
  const photo = args._[1];
  if (!photo) fail('Give the photo: videomatzyoni avatar <photo> --provider gemini|local');
  if (!['gemini', 'local'].includes(args.provider)) fail('Choose where the picture is made: --provider gemini (your Gemini key, the photo is sent to Google) or --provider local (free, on your GPU).');
  const pass = ['-I', tool, path.resolve(photo), '--provider', args.provider];
  for (const k of ['takes', 'style', 'out', 'size', 'seed', 'model']) if (typeof args[k] === 'string') pass.push('--' + k, args[k]);
  if (args.stage) pass.push('--stage');
  const py = probe('python', ['--version']) ? 'python' : 'py';
  const r = run(py, pass, { cwd: engine, allowFail: true });
  process.exit(r.status === null ? 1 : r.status);
}

function main() {
  const args = parseArgs(process.argv.slice(2));
  const cmd = args._[0];
  if (cmd === 'doctor') process.exit(doctor(args) ? 0 : 1);
  else if (cmd === 'install') install(args);
  else if (cmd === 'avatar') avatar(args);
  else if (cmd === 'where') log(`engine: ${enginePath(args)}\nskill:  ${path.join(skillsDir(args), 'doc-to-video-comp')}\npackage: ${PKG}`);
  else {
    log(fs.readFileSync(fileURLToPath(import.meta.url), 'utf8').split('\n').slice(1, 13).map((l) => l.replace(/^\/\/ ?/, '')).join('\n'));
    process.exit(cmd ? 1 : 0);
  }
}

const real = (p) => { try { return fs.realpathSync(p); } catch { return path.resolve(p); } };
if (process.argv[1] && real(process.argv[1]) === real(fileURLToPath(import.meta.url))) main();
