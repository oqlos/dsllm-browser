// Capability contract, safe offline fallback (DB-01), and browser cache report (DB-02).
import {verifyModelManifest} from './model-router.mjs';

export const CAPABILITY_CONTRACT_SCHEMA = 'oqlos.dsllm-browser.capability/v1';
export const CACHE_REPORT_SCHEMA = 'oqlos.dsllm-browser.cache-report/v1';
const VALID_RUNTIMES = new Set(['pwa', 'tauri']);

export function probeRuntimeCapability({
  runtimeKind,
  runtimeAvailable = false,
  expectedModelId,
  expectedModelSha256,
  actualModelManifest = null,
  expectedSchemaVersion,
  actualSchemaVersion = null,
}) {
  if (!VALID_RUNTIMES.has(runtimeKind)) {
    throw new Error(`Unsupported runtimeKind: ${runtimeKind}`);
  }
  if (!runtimeAvailable) {
    return {
      schema: CAPABILITY_CONTRACT_SCHEMA,
      runtimeKind,
      status: 'UNAVAILABLE_FALLBACK_MANUAL',
      aiAvailable: false,
      fallbackMode: 'manual_description',
      allowAutoExecution: false,
    };
  }

  let verified;
  try {
    verified = verifyModelManifest(actualModelManifest);
  } catch (err) {
    return {
      schema: CAPABILITY_CONTRACT_SCHEMA,
      runtimeKind,
      status: 'INVALID_MODEL_MANIFEST',
      aiAvailable: false,
      fallbackMode: 'manual_description',
      allowAutoExecution: false,
      error: String(err?.message || err),
    };
  }

  if (verified.id !== expectedModelId || verified.sha256 !== expectedModelSha256) {
    return {
      schema: CAPABILITY_CONTRACT_SCHEMA,
      runtimeKind,
      status: 'MODEL_VERSION_MISMATCH',
      aiAvailable: false,
      fallbackMode: 'manual_description',
      allowAutoExecution: false,
      expectedModelId,
      actualModelId: verified.id,
      expectedModelSha256,
      actualModelSha256: verified.sha256,
    };
  }

  if (actualSchemaVersion !== expectedSchemaVersion) {
    return {
      schema: CAPABILITY_CONTRACT_SCHEMA,
      runtimeKind,
      status: 'SCHEMA_VERSION_MISMATCH',
      aiAvailable: false,
      fallbackMode: 'manual_description',
      allowAutoExecution: false,
      expectedSchemaVersion,
      actualSchemaVersion,
    };
  }

  return {
    schema: CAPABILITY_CONTRACT_SCHEMA,
    runtimeKind,
    status: 'READY',
    aiAvailable: true,
    fallbackMode: null,
    allowAutoExecution: false,
    modelId: verified.id,
    modelSha256: verified.sha256,
    schemaVersion: actualSchemaVersion,
  };
}

export function buildBrowserCacheReport(environments = []) {
  const rows = environments.map((env) => {
    const measured = Boolean(env?.measured);
    if (!measured) {
      return {
        environment: String(env?.environment || 'unknown'),
        status: 'NOT_RUN',
        hits: null,
        misses: null,
        memoryBytes: null,
        evictedCount: null,
      };
    }
    return {
      environment: String(env.environment),
      status: 'MEASURED',
      hits: Number(env.hits),
      misses: Number(env.misses),
      memoryBytes: Number(env.memoryBytes),
      evictedCount: Number(env.evictedCount),
    };
  });
  const requiredCount = 2;
  const measuredCount = rows.filter((r) => r.status === 'MEASURED').length;
  return {
    schema: CACHE_REPORT_SCHEMA,
    requiredEnvironments: requiredCount,
    measuredEnvironments: measuredCount,
    status: measuredCount >= requiredCount ? 'COMPLETE' : 'NOT_RUN',
    environments: rows,
  };
}
