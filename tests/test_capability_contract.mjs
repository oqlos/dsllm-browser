import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import {
  buildBrowserCacheReport,
  probeRuntimeCapability,
} from '../src/capability-contract.mjs';

const VALID_SHA = 'a'.repeat(64);
const COMMIT = 'b'.repeat(40);
const VALID_MANIFEST = {
  id: 'd1-omni-600m',
  size: 1024,
  url: `https://huggingface.co/org/repo/resolve/${COMMIT}/model.gguf`,
  sha256: VALID_SHA,
};

test('PWA and Tauri without local runtime fall back safely to manual description', () => {
  for (const runtimeKind of ['pwa', 'tauri']) {
    const res = probeRuntimeCapability({
      runtimeKind,
      runtimeAvailable: false,
      expectedModelId: 'd1-omni-600m',
      expectedModelSha256: VALID_SHA,
      expectedSchemaVersion: 'v1',
    });
    assert.equal(res.status, 'UNAVAILABLE_FALLBACK_MANUAL');
    assert.equal(res.aiAvailable, false);
    assert.equal(res.fallbackMode, 'manual_description');
    assert.equal(res.allowAutoExecution, false);
  }
});

test('runtime capability checks model id, sha256, and response schema version', () => {
  const ready = probeRuntimeCapability({
    runtimeKind: 'tauri',
    runtimeAvailable: true,
    expectedModelId: 'd1-omni-600m',
    expectedModelSha256: VALID_SHA,
    actualModelManifest: VALID_MANIFEST,
    expectedSchemaVersion: 'v1',
    actualSchemaVersion: 'v1',
  });
  assert.equal(ready.status, 'READY');
  assert.equal(ready.aiAvailable, true);
  assert.equal(ready.allowAutoExecution, false);

  const modelMismatch = probeRuntimeCapability({
    runtimeKind: 'pwa',
    runtimeAvailable: true,
    expectedModelId: 'd1-omni-600m',
    expectedModelSha256: 'c'.repeat(64),
    actualModelManifest: VALID_MANIFEST,
    expectedSchemaVersion: 'v1',
    actualSchemaVersion: 'v1',
  });
  assert.equal(modelMismatch.status, 'MODEL_VERSION_MISMATCH');
  assert.equal(modelMismatch.fallbackMode, 'manual_description');

  const schemaMismatch = probeRuntimeCapability({
    runtimeKind: 'pwa',
    runtimeAvailable: true,
    expectedModelId: 'd1-omni-600m',
    expectedModelSha256: VALID_SHA,
    actualModelManifest: VALID_MANIFEST,
    expectedSchemaVersion: 'v2',
    actualSchemaVersion: 'v1',
  });
  assert.equal(schemaMismatch.status, 'SCHEMA_VERSION_MISMATCH');
  assert.equal(schemaMismatch.fallbackMode, 'manual_description');
});

test('unmeasured physical browser cache environments report NOT_RUN honestly', () => {
  const report = buildBrowserCacheReport([
    {environment: 'chromium-desktop', measured: false},
    {environment: 'webkit-mobile', measured: false},
  ]);
  assert.equal(report.status, 'NOT_RUN');
  assert.equal(report.measuredEnvironments, 0);
  assert.equal(report.environments[0].status, 'NOT_RUN');
  assert.equal(report.environments[0].hits, null);
});

test('recorded two-browser OPFS measurement satisfies DB-02 cache report contract', () => {
  const reportUrl = new URL('../docs/browser-cache-report.json', import.meta.url);
  const recorded = JSON.parse(readFileSync(reportUrl, 'utf8'));
  const rebuilt = buildBrowserCacheReport(
    recorded.environments.map((env) => ({
      environment: env.environment,
      measured: env.status === 'MEASURED',
      hits: env.hits,
      misses: env.misses,
      memoryBytes: env.memoryBytes,
      evictedCount: env.evictedCount,
    })),
  );
  assert.equal(recorded.schema, 'oqlos.dsllm-browser.cache-report/v1');
  assert.equal(recorded.status, 'COMPLETE');
  assert.equal(recorded.measuredEnvironments, 2);
  assert.deepEqual(rebuilt.environments, recorded.environments.map(({details: _details, ...row}) => row));
  for (const env of recorded.environments) {
    assert.equal(env.status, 'MEASURED');
    assert.ok(env.hits > 0);
    assert.ok(env.misses > 0);
    assert.ok(env.memoryBytes > 0);
    assert.ok(env.evictedCount > 0);
    assert.equal(env.details.limitRejected, true);
    assert.equal(env.details.tamperRejected, true);
    assert.equal(env.details.persistedAcrossReload, true);
    assert.equal(env.details.countAfterCleanup, 0);
  }
  assert.ok(recorded.unmeasuredEnvironments.every((item) => item.status === 'NOT_RUN'));
});
