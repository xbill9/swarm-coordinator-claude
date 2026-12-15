// Copyright 2026 Google LLC
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//     http://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.
//
// Added in the Claude Code port (swarm-coordinator-claude).

// The standalone board (`main.mjs --serve`), used by hosts without a sidecar panel.

import './_isolate.mjs';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SERVER = path.resolve(__dirname, '..', '..', 'sidecars', 'board', 'lib', 'server.mjs');

function makeRepo() {
  const repo = fs.mkdtempSync(path.join(os.tmpdir(), 'standalone-board-'));
  execFileSync('git', ['init', '-q', '-b', 'main', repo]);
  execFileSync('git', ['-C', repo, '-c', 'user.email=d@example.com', '-c', 'user.name=D',
    'commit', '-q', '--allow-empty', '-m', 'init']);
  const coord = path.join(repo, '.agents', 'coordinator');
  fs.mkdirSync(coord, { recursive: true });
  fs.writeFileSync(path.join(coord, 'coordinator.json'),
    JSON.stringify({ backlog_source: 'local', delivery_mode: 'local_branch' }));
  return fs.realpathSync(repo);
}

test('the standalone board serves the page, scopes to its repo and guards writes', async () => {
  const { startStandaloneServer } = await import(pathToFileURL(SERVER).href);
  const repo = makeRepo();
  const started = await startStandaloneServer({ port: 0, repoDir: repo, token: 'tkn' });
  try {
    const base = `http://127.0.0.1:${started.port}`;
    assert.match(started.url, /\?token=tkn&workspaceUri=/);
    assert.ok(started.url.includes(encodeURIComponent(repo)));

    const page = await fetch(`${base}/`);
    assert.equal(page.status, 200);
    assert.match(await page.text(), /<html/i);

    const auth = { headers: { 'X-Sidecar-Token': 'tkn' } };
    assert.equal((await fetch(`${base}/api/state`)).status, 401, 'reads need the token too');
    assert.equal((await fetch(`${base}/api/settings`)).status, 401);
    const state = await (await fetch(`${base}/api/state`, auth)).json();
    assert.equal(state.projectUnknown, false);
    assert.equal(state.activeRepoRoot, repo);

    const noToken = await fetch(`${base}/api/action`, { method: 'POST', body: '{}' });
    assert.equal(noToken.status, 401);
    const withToken = await fetch(`${base}/api/action`, {
      method: 'POST',
      body: JSON.stringify({ action: 'no_such_action' }),
      headers: { 'X-Sidecar-Token': 'tkn', 'Content-Type': 'application/json' },
    });
    assert.notEqual(withToken.status, 401);
  } finally {
    await new Promise((done) => started.server.close(done));
    fs.rmSync(repo, { recursive: true, force: true });
  }
});

function getWithHost(port, hostHeader, path) {
  return new Promise((done, fail) => {
    const req = http.request(
      { host: '127.0.0.1', port, path, headers: { Host: hostHeader, 'X-Sidecar-Token': 't' } },
      (res) => {
        res.resume();
        res.on('end', () => done(res.statusCode));
      }
    );
    req.on('error', fail);
    req.end();
  });
}

test('the standalone board refuses a Host it was not started on (DNS rebinding)', async () => {
  const { startStandaloneServer } = await import(pathToFileURL(SERVER).href);
  const started = await startStandaloneServer({ port: 0, token: 't' });
  try {
    const { port } = started;
    assert.equal(await getWithHost(port, `evil.example:${port}`, '/api/state'), 421);
    assert.equal(await getWithHost(port, `evil.example:${port}`, '/'), 421);
    assert.equal(await getWithHost(port, `127.0.0.1:${port}`, '/api/state'), 200);
    assert.equal(await getWithHost(port, `localhost:${port}`, '/'), 200);
  } finally {
    await new Promise((done) => started.server.close(done));
  }
});

test('the standalone board listens on the loopback address by default', async () => {
  const { startStandaloneServer } = await import(pathToFileURL(SERVER).href);
  const started = await startStandaloneServer({ port: 0, token: 't' });
  try {
    assert.equal(started.server.address().address, '127.0.0.1');
    assert.match(started.url, /^http:\/\/127\.0\.0\.1:\d+\/\?token=t$/);
  } finally {
    await new Promise((done) => started.server.close(done));
  }
});
