const fs = require('fs');

async function findExisting(request) {
  try {
    return (await request()).data;
  } catch (error) {
    if (error.status !== 404) throw error;
    return null;
  }
}

function releaseInputs(context) {
  return {
    ...context.repo,
    sha: context.sha,
    tag: process.env.RELEASE_TAG,
    zipName: process.env.ZIP_NAME,
    zipSha256: process.env.ZIP_SHA256,
    notes: fs.readFileSync(process.env.NOTES_FILE, 'utf8').trim(),
  };
}

async function ensureSourceTag(github, inputs) {
  const { owner, repo, sha, tag } = inputs;
  const ref = await findExisting(() => github.rest.git.getRef({ owner, repo, ref: `tags/${tag}` }));
  if (!ref) {
    await github.rest.git.createRef({ owner, repo, ref: `refs/tags/${tag}`, sha });
  } else if (ref.object.type !== 'commit' || ref.object.sha !== sha) {
    throw new Error('Release tag does not point to the packaged source commit');
  }
}

function requireMatchingDraft(draft, inputs) {
  if (!draft.draft || draft.tag_name !== inputs.tag || draft.target_commitish !== inputs.sha) {
    throw new Error('Expected an unpublished draft for the packaged source commit');
  }
}

async function draftAssets(github, inputs, release_id) {
  const { owner, repo } = inputs;
  const assets = await github.paginate(github.rest.repos.listReleaseAssets, { owner, repo, release_id });
  if (assets.length > 1 || assets.some(asset => asset.name !== inputs.zipName)) {
    throw new Error('Draft contains unexpected release assets; refusing to replace them');
  }
  return assets;
}

async function uploadPackage(github, inputs, draft) {
  const { owner, repo, zipName, zipSha256 } = inputs;
  const [asset] = await draftAssets(github, inputs, draft.id);
  if (asset && asset.state === 'uploaded' && asset.digest === `sha256:${zipSha256}`) return;
  if (asset) await github.rest.repos.deleteReleaseAsset({ owner, repo, asset_id: asset.id });
  await github.rest.repos.uploadReleaseAsset({
    owner, repo, release_id: draft.id, name: zipName,
    data: fs.readFileSync(process.env.ZIP_PATH),
    headers: { 'content-type': 'application/zip' },
  });
}

async function prepareDraft({ github, context, core }) {
  const inputs = releaseInputs(context);
  const { owner, repo, sha, tag, notes } = inputs;
  let draft = await findExisting(() => github.rest.repos.getReleaseByTag({ owner, repo, tag }));
  if (draft) requireMatchingDraft(draft, inputs);
  await ensureSourceTag(github, inputs);
  if (draft) {
    await draftAssets(github, inputs, draft.id);
    await github.rest.repos.updateRelease({ owner, repo, release_id: draft.id, body: notes });
  } else {
    draft = (await github.rest.repos.createRelease({
      owner, repo, tag_name: tag, target_commitish: sha, name: tag, body: notes, draft: true,
    })).data;
  }
  await uploadPackage(github, inputs, draft);
  core.setOutput('release-id', draft.id);
}

function requireUploadedPackage(assets, inputs) {
  if (assets.length !== 1 || assets[0].state !== 'uploaded') {
    throw new Error('Expected exactly one uploaded module ZIP with its original filename');
  }
  if (assets[0].digest !== `sha256:${inputs.zipSha256}`) {
    throw new Error('Uploaded ZIP digest differs from the validated package');
  }
}

async function publishDraft({ github, context }) {
  const inputs = releaseInputs(context);
  const { owner, repo, sha, tag, notes } = inputs;
  const { data: ref } = await github.rest.git.getRef({ owner, repo, ref: `tags/${tag}` });
  if (ref.object.type !== 'commit' || ref.object.sha !== sha) {
    throw new Error('Release tag does not point to the packaged source commit');
  }
  const release_id = Number(process.env.RELEASE_ID);
  const { data: draft } = await github.rest.repos.getRelease({ owner, repo, release_id });
  requireMatchingDraft(draft, inputs);
  if ((draft.body || '').trim() !== notes) {
    throw new Error('Draft release notes differ from the generated changelog');
  }
  const assets = await draftAssets(github, inputs, release_id);
  requireUploadedPackage(assets, inputs);
  await github.rest.repos.updateRelease({ owner, repo, release_id, draft: false, make_latest: 'true' });
  const { data: published } = await github.rest.repos.getRelease({ owner, repo, release_id });
  if (published.draft) throw new Error('Release was not published; refusing to sync metadata');
}

module.exports = { prepareDraft, publishDraft };
