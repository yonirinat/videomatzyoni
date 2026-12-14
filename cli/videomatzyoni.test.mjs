import { test } from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';
import { parseArgs, localRef, hfCode, enginePath, SKILLS } from './videomatzyoni.mjs';

test('parseArgs: positionals, flags and values', () => {
  const a = parseArgs(['install', '--engine', 'D:\\eng', '--dry-run', '--only', 'skill,tools', 'x']);
  assert.deepEqual(a._, ['install', 'x']);
  assert.deepEqual([a.engine, a['dry-run'], a.only], ['D:\\eng', true, 'skill,tools']);
});

test('enginePath: --engine wins and is made absolute', () => {
  assert.equal(enginePath({ engine: 'some/dir' }), path.resolve('some/dir'));
});

test('localRef: editable, local path and wheel URL from the recorded environment', () => {
  const eng = 'C:\\eng';
  assert.deepEqual(localRef('-e file:///<ENGINE>/audio/tools/ACE-Step-1.5', eng), ['-e', path.normalize('C:/eng/audio/tools/ACE-Step-1.5')]);
  assert.deepEqual(localRef('nano-vllm @ file:///<ENGINE>/audio/tools/ACE-Step-1.5/acestep/third_parts/nano-vllm', eng),
    [path.normalize('C:/eng/audio/tools/ACE-Step-1.5/acestep/third_parts/nano-vllm')]);
  assert.deepEqual(localRef('flash-attn @ https://example.org/flash_attn-2.8.2-cp311-win_amd64.whl', eng), ['https://example.org/flash_attn-2.8.2-cp311-win_amd64.whl']);
  assert.equal(localRef('numpy==2.0.0', eng), null);
});

test('hfCode: files into a folder, a whole repo into a folder, a whole repo into the shared cache', () => {
  const files = hfCode('Org/Repo', ['config.json', 'w/tiny.pt'], 'C:\\eng\\ckpt');
  assert.match(files, /hf_hub_download/);
  assert.match(files, /local_dir="C:\\\\eng\\\\ckpt"/);
  assert.match(hfCode('Org/Repo', null, 'C:\\eng\\ckpt'), /snapshot_download as d\nprint\(d\("Org\/Repo", local_dir="C:/);
  assert.match(hfCode('Org/Repo', null, null), /local_dir=None\)\)$/);
  assert.match(hfCode('Org/Repo', ['a.onnx'], null), /local_dir=None/);
});

test('skills: every skill the installer copies is in the package, with its name in the front matter', () => {
  const root = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'skill');
  assert.deepEqual(SKILLS.map((s) => s.name), ['doc-to-video-comp', 'humanizer']);
  for (const s of SKILLS) {
    const text = fs.readFileSync(path.join(root, s.name, 'SKILL.md'), 'utf8');
    assert.match(text, new RegExp('^---\\r?\\nname: ' + s.name + '\\r?\\n'));
  }
  // a third-party skill keeps its own licence text next to it
  assert.match(fs.readFileSync(path.join(root, 'humanizer', 'LICENSE'), 'utf8'), /MIT License/);
});
