const fs = require('fs');
const { prepareDraft, publishDraft } = require('./release.js');

const directory = process.argv[2];
Object.assign(process.env, {
  RELEASE_TAG: 'v2.0.0', ZIP_NAME: 'OriginHDRFix-v2.0.0-42.zip', ZIP_SHA256: 'package-sha256',
  NOTES_FILE: directory + '/notes.md', ZIP_PATH: directory + '/package.zip',
});
const context = { repo: { owner: 'owner', repo: 'repo' }, sha: 'source-sha' };
const core = { setOutput: (name, value) => { if (name === 'release-id') process.env.RELEASE_ID = String(value); } };

function requireState(condition, message) {
  if (!condition) throw new Error(message);
}

function httpError(status) {
  return Object.assign(new Error('HTTP ' + status), { status });
}

function releaseBoundary() {
  const state = { ref: null, draft: null, assets: [], failUpload: false, denied: false, writes: 0 };
  const sourceRef = () => ({ object: { type: 'commit', sha: context.sha } });
  const github = {
    rest: {
      git: {
        getRef: async () => {
          if (state.denied) throw httpError(403);
          if (!state.ref) throw httpError(404);
          return { data: state.ref };
        },
        createRef: async ({ sha }) => {
          requireState(!state.ref, 'must not create an existing tag');
          state.ref = { object: { type: 'commit', sha } };
          state.writes++;
        },
      },
      repos: {
        getReleaseByTag: async () => {
          if (!state.draft) throw httpError(404);
          return { data: state.draft };
        },
        createRelease: async parameters => {
          requireState(!state.draft, 'must not create an existing draft');
          state.draft = { ...parameters, id: 12 };
          state.writes++;
          return { data: state.draft };
        },
        updateRelease: async parameters => {
          Object.assign(state.draft, parameters);
          state.writes++;
        },
        listReleaseAssets: async () => ({ data: state.assets }),
        getRelease: async () => ({ data: state.draft }),
        deleteReleaseAsset: async ({ asset_id }) => {
          state.assets = state.assets.filter(asset => asset.id !== asset_id);
          state.writes++;
        },
        uploadReleaseAsset: async ({ name, data }) => {
          requireState(data.equals(fs.readFileSync(process.env.ZIP_PATH)), 'uploaded package bytes changed');
          const asset = { id: 34, name, state: 'uploaded', digest: 'sha256:package-sha256' };
          state.assets.push(asset);
          state.writes++;
          if (state.failUpload) {
            state.failUpload = false;
            Object.assign(asset, { state: 'starter', digest: null });
            throw httpError(502);
          }
        },
      },
    },
    paginate: async (request, parameters) => (await request(parameters)).data,
  };
  return { state, github, sourceRef };
}

function existingDraft() {
  return { id: 12, draft: true, tag_name: 'v2.0.0', target_commitish: context.sha, body: 'old draft notes' };
}

async function expectFailure(operation) {
  let failed = false;
  try { await operation(); } catch { failed = true; }
  requireState(failed, 'expected the operation to reject unsafe state');
}

async function main() {
  for (const scenario of ['new', 'tag-only', 'empty-draft', 'uploaded', 'stale-asset', 'interrupted-upload']) {
    const { state, github, sourceRef } = releaseBoundary();
    if (scenario !== 'new') state.ref = sourceRef();
    if (['empty-draft', 'uploaded', 'stale-asset'].includes(scenario)) state.draft = existingDraft();
    if (['uploaded', 'stale-asset'].includes(scenario)) {
      state.assets = [{ id: 34, name: process.env.ZIP_NAME, state: 'uploaded',
        digest: scenario === 'uploaded' ? 'sha256:package-sha256' : 'sha256:stale' }];
    }
    if (scenario === 'interrupted-upload') {
      state.failUpload = true;
      await expectFailure(() => prepareDraft({ github, context, core }));
      requireState(state.ref && state.draft.draft, 'interruption must retain the source tag and draft');
    }
    await prepareDraft({ github, context, core });
    requireState(state.draft.draft && state.assets.length === 1, 'prepared draft must have one asset');
    requireState(state.draft.body === fs.readFileSync(process.env.NOTES_FILE, 'utf8').trim(), 'draft notes must match');
    await publishDraft({ github, context });
    requireState(!state.draft.draft && state.ref.object.sha === context.sha, 'publish must keep the source tag');
  }

  for (const scenario of ['wrong-source', 'published', 'unexpected-asset', 'denied']) {
    const { state, github, sourceRef } = releaseBoundary();
    state.ref = sourceRef();
    if (scenario === 'wrong-source') state.ref.object.sha = 'other-source';
    if (scenario === 'published') state.draft = { ...existingDraft(), draft: false };
    if (scenario === 'unexpected-asset') {
      state.draft = existingDraft();
      state.assets = [{ id: 35, name: 'user-file.txt' }];
    }
    if (scenario === 'denied') state.denied = true;
    const snapshot = JSON.stringify(state);
    await expectFailure(() => prepareDraft({ github, context, core }));
    requireState(JSON.stringify(state) === snapshot, 'unsafe release state must remain untouched');
  }
  for (const scenario of ['changed-tag', 'changed-notes', 'changed-digest', 'already-published']) {
    const { state, github } = releaseBoundary();
    await prepareDraft({ github, context, core });
    if (scenario === 'changed-tag') state.ref.object.sha = 'other-source';
    if (scenario === 'changed-notes') state.draft.body = 'different release notes';
    if (scenario === 'changed-digest') state.assets[0].digest = 'sha256:different';
    if (scenario === 'already-published') state.draft.draft = false;
    const snapshot = JSON.stringify(state);
    await expectFailure(() => publishDraft({ github, context }));
    requireState(JSON.stringify(state) === snapshot, 'verification failure must not modify the release');
  }
  console.log('Release recovery regression checks passed.');
}
main().catch(error => { console.error(error); process.exitCode = 1; });
