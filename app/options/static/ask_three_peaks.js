'use strict';

const form = document.getElementById('question-form');
const input = document.getElementById('question');
const sourceInput = document.getElementById('source-urls');
const askButton = document.getElementById('ask');
const newQuestion = document.getElementById('new-question');
const continueTopic = document.getElementById('continue-topic');
const printDiscussion = document.getElementById('print-discussion');
const preview = document.getElementById('discussion-preview');
const printContent = document.getElementById('print-content');
const status = document.getElementById('request-status');
const conversation = document.getElementById('conversation');
const examples = document.getElementById('examples');
const history = [];
const discussion = [];
let answerCount = 0;

const params = new URLSearchParams(location.search);
const dashboardTopic = params.get('context');
const embedded = params.get('embedded') === '1' && window.parent !== window;
if (embedded) {
  document.documentElement.classList.add('embedded-ask');
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !preview.open) window.parent.postMessage({type: 'rhtc:ask-close'}, location.origin);
  });
}
const dateValue = key => /^\d{4}-\d{2}-\d{2}$/.test(params.get(key) || '') ? params.get(key) : null;
const dashboardAccounts = ['All Accounts', 'Fidelity Brokerage', 'Fidelity IRA', 'Schwab PRCA',
  'Vanguard 401k', 'Vanguard IRA-M', 'No account'];
let dashboardContext = null;
if (dashboardTopic) {
  const scope = params.get('account');
  const tickers = (params.get('ticker') || '').split(/,\s*/).filter(ticker => /^[A-Z][A-Z0-9.\-]{0,9}$/.test(ticker)).slice(0, 20);
  dashboardContext = {
    account: dashboardAccounts.includes(scope) ? scope : 'All Accounts',
    tickers, start: dateValue('from'), through: dateValue('through')
  };
  const label = [dashboardContext.account, tickers.join(', '),
    [dashboardContext.start, dashboardContext.through].filter(Boolean).join(' to ')].filter(Boolean).join(' · ');
  document.getElementById('dashboard-question-context').textContent = label;
  input.value = 'What should I know about ' + dashboardTopic.slice(0, 500) +
    (tickers.length ? ' for ' + tickers.join(', ') : '') + '?';
  window.history.replaceState(null, '', location.pathname);
}


const labels = {
  answered: 'Answered from research evidence',
  partial: 'Partially answered',
  insufficient_evidence: 'Insufficient evidence',
};

function element(tag, content, className) {
  const node = document.createElement(tag);
  if (content !== undefined) node.textContent = content;
  if (className) node.className = className;
  return node;
}

function addPoint(parent, point, turnId, citations, tag) {
  const line = element(tag, point.text);
  for (const id of point.sources) {
    if (!citations.has(id)) continue;
    const link = element('a', '[' + id + ']', 'citation');
    link.href = '#' + turnId + '-' + id;
    link.addEventListener('click', () => {
      const reference = document.getElementById(turnId + '-' + id);
      reference.parentElement.open = true;
      reference.open = true;
    });
    line.append(link);
  }
  parent.append(line);
  return line;
}

function addTrackingButton(line, point, sources, context) {
  const actions = element('div', undefined, 'watch-tracking');
  const button = element('button', 'Add to Suggested tracking');
  const feedback = element('span', '', 'form-note');
  feedback.setAttribute('role', 'status');
  button.type = 'button';
  actions.append(button, feedback);
  line.append(actions);
  button.addEventListener('click', async () => {
    button.disabled = true;
    feedback.textContent = 'Saving…';
    try {
      const result = await request('/options/api/dashboard-review/suggestions', {
        text: point.text,
        context,
        sources: point.sources.map(id => sources.get(id)).filter(source => source?.url)
          .slice(0, 32).map(source => ({title: source.title.slice(0, 300), url: source.url}))
      });
      const messages = {pending: 'Added to Suggested tracking', defer: 'Already deferred',
        confirm: 'Already tracking', deny: 'Previously dismissed', removed: 'Previously removed'};
      button.textContent = messages[result.decision] || messages.pending;
      feedback.textContent = '';
      if (result.decision === 'pending') {
        const link = element('a', 'View suggestions');
        link.href = '/options/#review-suggestions';
        if (embedded) link.addEventListener('click', event => {
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
          event.preventDefault();
          window.parent.postMessage({type: 'rhtc:ask-suggestions'}, location.origin);
        });
        feedback.append(link);
      }
    } catch (error) {
      feedback.textContent = error.message || 'Could not save the suggestion.';
      button.disabled = false;
    }
  });
}

function renderAnswer(question, answer) {
  const turnId = 'answer-' + (++answerCount);
  const article = element('article', undefined, 'answer');
  article.id = turnId;
  const heading = element('h2', question);
  heading.tabIndex = -1;
  article.append(heading, element('p', labels[answer.status], 'answer-meta'));
  const citations = new Map(answer.sources.map(source => [source.id, source]));
  article.append(element('h3', 'Bottom line'));
  addPoint(article, answer.bottom_line, turnId, citations, 'p');
  for (const [title, points, tracking] of [
    ['What changed and why it matters', answer.developments],
    ['Risks, conflicting signals and gaps', answer.risks_and_gaps],
    ['Hypotheses to test', answer.hypotheses],
    ['What to watch next', answer.what_to_watch, true],
  ]) {
    if (!points.length) continue;
    const list = element('ul');
    for (const point of points) {
      const line = addPoint(list, point, turnId, citations, 'li');
      if (tracking) addTrackingButton(line, point, citations, dashboardContext);
    }
    article.append(element('h3', title), list);
  }
  if (answer.sources.length) {
    const sources = element('details', undefined, 'references');
    sources.append(element('summary', `Cited sources (${answer.sources.length})`));
    for (const source of answer.sources) {
      const reference = element('details');
      reference.id = turnId + '-' + source.id;
      reference.append(element('summary', [source.id, source.title, source.date?.slice(0, 10)].filter(Boolean).join(' · ')));
      reference.append(element('p', source.kind), element('p', source.detail));
      if (source.url) {
        const link = element('a', 'Open source');
        link.href = source.url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        reference.append(link);
      }
      sources.append(reference);
    }
    article.append(sources);
  }
  const coverage = element('details', undefined, 'references');
  coverage.append(element('summary', 'Research coverage'),
    element('p', Object.entries(answer.coverage).map(([name, count]) => `${name} (${count})`).join(' · ')));
  for (const gap of answer.coverage_gaps) coverage.append(element('p', gap));
  article.append(coverage);
  conversation.prepend(article);
  heading.focus();
}

examples.addEventListener('click', event => {
  const button = event.target.closest('button');
  if (!button) return;
  input.value = button.textContent.trim();
  input.focus();
});

continueTopic.addEventListener('click', () => input.focus());

let cachedBrief = null;
let preparingBrief = false;
const discussionLimit = 24;

function discussionInput() {
  const sources = new Map();
  const sourceKeys = new Map();
  const turns = discussion.map(({question, answer}) => {
    const ids = new Map();
    for (const source of answer.sources) {
      const key = JSON.stringify([source.kind, source.title, source.date, source.url, source.detail]);
      if (!sourceKeys.has(key)) {
        const id = 'R' + (sources.size + 1);
        sources.set(id, source);
        sourceKeys.set(key, id);
      }
      ids.set(source.id, sourceKeys.get(key));
    }
    const findings = [answer.bottom_line, ...answer.developments, ...answer.risks_and_gaps,
      ...answer.hypotheses.map(point => ({...point, text: 'Hypothesis: ' + point.text})),
      ...answer.what_to_watch].map(point => point.text + point.sources
        .filter(id => ids.has(id)).map(id => ' [' + ids.get(id) + ']').join('')).join('\n');
    return {question, findings: findings.slice(0, 18000), source_ids: [...new Set(ids.values())]};
  });
  return {sources, turns};
}

function renderBrief(brief, sources) {
  const date = new Intl.DateTimeFormat(undefined, {dateStyle: 'medium', timeStyle: 'short'});
  printContent.replaceChildren(element('h1', brief.title),
    element('p', 'Three Peaks Research · ' + date.format(new Date()), 'answer-meta'));
  const cited = new Set();
  const paragraph = (parent, point) => {
    const text = element('p', point.text);
    for (const id of point.sources) {
      if (!sources.has(id)) continue;
      cited.add(id);
      const citation = element('a', '[' + id + ']', 'citation');
      citation.href = '#summary-source-' + id;
      text.append(citation);
    }
    parent.append(text);
  };
  for (const {heading, paragraphs} of brief.sections) {
    const section = element('section', undefined, 'print-turn');
    if (heading) section.append(element('h2', heading));
    for (const point of paragraphs) paragraph(section, point);
    printContent.append(section);
  }
  if (cited.size) {
    const references = element('section', undefined, 'print-turn');
    references.append(element('h2', 'Cited sources'));
    const list = element('ul');
    for (const id of cited) {
      const source = sources.get(id);
      const label = [id, source.title, source.date?.slice(0, 10)].filter(Boolean).join(' · ');
      const row = element('li');
      row.id = 'summary-source-' + id;
      if (source.url) {
        const link = element('a', label);
        link.href = source.url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        row.append(link);
      } else row.textContent = label;
      list.append(row);
    }
    references.append(list);
    printContent.append(references);
  }
}

const attachments = [];
const uploadControls = document.getElementById('attachments');
const uploadStatus = document.getElementById('attachment-status');
function showAttachments() {
  uploadStatus.textContent = '';
  document.getElementById('attachment-list').replaceChildren(...attachments.map((file, index) => {
    const row = element('div', undefined, 'form-actions');
    const remove = element('button', 'Remove');
    remove.type = 'button';
    remove.setAttribute('aria-label', 'Remove ' + file.name);
    remove.onclick = () => { attachments.splice(index, 1); showAttachments(); };
    if (isImage(file)) {
      const preview = new Image();
      preview.alt = '';
      const url = URL.createObjectURL(file);
      preview.onload = preview.onerror = () => URL.revokeObjectURL(url);
      preview.src = url;
      row.append(preview);
    }
    row.append(element('span', file.name), remove);
    const ocr = imageText.get(file);
    if (ocr && imageMode.value !== 'image') {
      const label = element('label', 'Extracted text · review before submitting');
      if (ocr.note) label.append(element('p', ocr.note, 'form-note'));
      const editor = element('textarea');
      editor.rows = 4;
      editor.spellcheck = false;
      editor.value = ocr.text;
      editor.oninput = () => { ocr.text = editor.value; };
      label.append(editor);
      row.append(label);
    }
    return row;
  }));
}

async function prepareUpload(file) {
  if (!file.size) throw Error('Choose a nonempty file.');
  if (!file.type.startsWith('image/') && !/\.(png|jpe?g|webp|heic|heif)$/i.test(file.name)) {
    if (!/\.(pdf|txt|csv|md)$/i.test(file.name)) throw Error('Choose a supported document or photo.');
    if (!/\.pdf$/i.test(file.name) && file.size > 60000) throw Error('Text files must be 60 KB or smaller.');
    return file;
  }
  const url = URL.createObjectURL(file);
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    const canvas = document.createElement('canvas');
    const scale = Math.min(1, 2400 / Math.max(image.naturalWidth, image.naturalHeight));
    canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
    canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = 'white';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', .92));
    canvas.width = canvas.height = 0;
    if (!blob) throw Error();
    return new File([blob], file.name.replace(/\.[^.]+$/, '') + '.jpg', {type:'image/jpeg'});
  } catch {
    throw Error('Could not read this photo. Try JPEG or PNG.');
  } finally {
    URL.revokeObjectURL(url);
  }
}

const imageMode = document.getElementById('image-mode');
const imageText = new WeakMap();
const isImage = file => file.type.startsWith('image/');
const modeHelp = document.getElementById('image-mode-help');

async function prepareAttachments(files) {
  uploadControls.disabled = askButton.disabled = newQuestion.disabled = true;
  uploadStatus.textContent = 'Preparing attachments…';
  try {
    if (attachments.length + files.length > 4) throw Error('Choose up to 4 attachments.');
    const added = [];
    for (const file of files) added.push(await prepareUpload(file));
    if ([...attachments, ...added].reduce((n, f) => n + f.size, 0) > 10 * 1024 * 1024)
      throw Error('Choose attachments totaling at most 10 MB.');
    attachments.push(...added);
    if (imageMode.value !== 'image') {
      for (const image of attachments.filter(isImage)) {
        if (imageText.has(image)) continue;
        uploadStatus.textContent = 'Reading text from ' + image.name + '…';
        try {
          const response = await fetch('/options/api/ask-three-peaks/ocr', {method:'POST', body:image});
          const result = await response.json();
          if (!response.ok) throw Error(result.detail || 'Could not extract text.');
          imageText.set(image, {text:result.text, note:result.partial ? 'Only the first 50,000 characters were extracted.' : ''});
        } catch (error) {
          imageText.set(image, {text:'', note:error.message});
        }
      }
    }
    showAttachments();
  } catch (error) {
    uploadStatus.textContent = error.message;
  } finally {
    uploadControls.disabled = newQuestion.disabled = false;
    askButton.disabled = discussion.length >= discussionLimit;
  }
}

function updateImageMode() {
  modeHelp.textContent = {
    both:'OpenAI receives each image and its reviewed text. Images without text are still analyzed.',
    text:'OpenAI receives only the reviewed text from each image. The dashboard server reads the image for OCR.',
    image:'OpenAI receives each image without separate OCR text.'
  }[imageMode.value];
}
imageMode.onchange = () => {
  updateImageMode();
  prepareAttachments([]);
};
updateImageMode();

input.addEventListener('paste', async event => {
  const clipboard = event.clipboardData;
  if (!clipboard) return;
  const images = Array.from(clipboard.files).filter(file => file.type.startsWith('image/'));
  if (!images.length) {
    for (const item of clipboard.items || []) {
      const file = item.type.startsWith('image/') && item.getAsFile();
      if (file) images.push(file);
    }
  }
  if (!images.length) return;
  event.preventDefault();
  if (input.readOnly || uploadControls.disabled || askButton.disabled) return;
  await prepareAttachments(images);
});

for (const button of uploadControls.querySelectorAll('[data-picker]')) {
  const picker = document.getElementById(button.dataset.picker);
  button.onclick = () => picker.click();
  picker.onchange = async () => {
    const files = Array.from(picker.files);
    picker.value = '';
    if (!files.length) return;
    await prepareAttachments(files);
  };
}

async function request(path, payload) {
  const uploading = path === '/options/api/ask-three-peaks' && attachments.length;
  const headers = {};
  let body = JSON.stringify(payload);
  if (uploading) {
    const data = new FormData();
    data.append('question', body);
    for (const [index, file] of attachments.entries()) {
      const mode = imageMode.value;
      const text = mode === 'image' ? '' : imageText.get(file)?.text.trim() || '';
      if (new Blob([text]).size > 60000) throw Error('Shorten extracted text to 60 KB per image.');
      if (isImage(file) && mode === 'text') {
        if (!text) throw Error('Enter text for ' + file.name + ', remove it or choose an image mode.');
        data.append('files', new File([text], 'image-' + (index + 1) + '.txt', {type:'text/plain'}));
      } else {
        data.append('files', file);
        if (text) data.append('ocr-' + index, text);
      }
    }
    body = data;
  } else {
    headers['Content-Type'] = 'application/json';
  }
  const response = await fetch(uploading ? path + '/uploads' : path, {
    method: 'POST',
    credentials: 'same-origin',
    headers, body,
  });
  const result = await response.json();
  if (path === '/options/api/ask-three-peaks' && (response.ok || response.headers.get('X-Analysis-Status') === 'credits')) {
    window.parent.postMessage({type:'rhtc:analysis', credits:!response.ok}, location.origin);
  }
  if (!response.ok) {
    throw new Error(typeof result.detail === 'string' ? result.detail : 'The request could not be processed.');
  }
  return result;
}

printDiscussion.addEventListener('click', async () => {
  if (preparingBrief || !discussion.length) return;
  preparingBrief = true;
  printDiscussion.disabled = newQuestion.disabled = true;
  status.classList.remove('error');
  try {
    if (!cachedBrief) {
      status.textContent = 'Writing a narrative summary of the discussion…';
      const {sources, turns} = discussionInput();
      const brief = await request('/options/api/ask-three-peaks/discussion-summary', {turns});
      cachedBrief = {brief, sources};
    }
    renderBrief(cachedBrief.brief, cachedBrief.sources);
    preview.showModal();
    status.textContent = 'Discussion summary ready.';
  } catch (error) {
    status.classList.add('error');
    status.textContent = error.message || 'Discussion summary failed. Try again.';
  } finally {
    preparingBrief = false;
    printDiscussion.disabled = newQuestion.disabled = false;
  }
});
document.getElementById('do-print').addEventListener('click', () => window.print());

const draftKey = 'three-peaks-draft:' + params.toString();
function saveDraft(draft) {
  try {
    if (draft) sessionStorage.setItem(draftKey, JSON.stringify(draft));
    else sessionStorage.removeItem(draftKey);
  } catch (_) { /* Private browsing may disable storage. */ }
}
try {
  const draft = JSON.parse(sessionStorage.getItem(draftKey));
  if (draft) {
    input.value = draft.question;
    sourceInput.value = draft.urls;
    status.textContent = 'Restored your unsent question and links. Review before retrying. Earlier discussion is not restored.';
  }
} catch (_) {}

newQuestion.addEventListener('click', () => {
  saveDraft(null);
  attachments.length = 0;
  showAttachments();
  history.length = 0;
  discussion.length = 0;
  cachedBrief = null;
  askButton.disabled = false;
  input.readOnly = false;
  conversation.replaceChildren();
  newQuestion.hidden = continueTopic.hidden = printDiscussion.hidden = true;
  examples.hidden = false;
  input.value = sourceInput.value = '';
  dashboardContext = null;
  document.getElementById('dashboard-question-context').textContent = '';
  input.placeholder = 'Ask Three Peaks';
  status.textContent = '';
  input.focus();
});

form.addEventListener('submit', async event => {
  event.preventDefault();
  const question = input.value.trim();
  const sourceUrls = sourceInput.value.split(/\s+/).filter(Boolean);
  if ((!question && !sourceUrls.length && !attachments.length) || askButton.disabled || preparingBrief) return;
  if (discussion.length >= discussionLimit) return;
  uploadControls.disabled = askButton.disabled = true;
  newQuestion.disabled = printDiscussion.disabled = true;
  input.readOnly = sourceInput.readOnly = true;
  status.classList.remove('error');
  saveDraft({question, urls:sourceInput.value});
  status.textContent = 'Reading saved research and preparing an answer…';
  try {
    const answer = await request('/options/api/ask-three-peaks', {question, source_urls: [...new Set(sourceUrls)], history: history.slice(-4), dashboard_context: dashboardContext});
    cachedBrief = null;
    const topic = question || (attachments.length ? 'Research attachments' : 'Research linked sources');
    attachments.length = 0;
    showAttachments();
    renderAnswer(topic, answer);
    saveDraft(null);
    discussion.push({question: topic, answer});
    const summary = [answer.bottom_line, ...answer.developments, ...answer.risks_and_gaps, ...answer.hypotheses, ...answer.what_to_watch]
      .map(point => point.text).join('\n');
    history.push({question: topic, answer: summary.slice(0, 2400)});
    if (history.length > 4) history.shift();
    input.value = '';
    sourceInput.value = (answer.source_urls || []).join('\n');
    input.placeholder = 'Follow-up question…';
    examples.hidden = true;
    newQuestion.hidden = continueTopic.hidden = printDiscussion.hidden = false;
    const unreadable = (answer.source_urls || []).length - (answer.coverage['Linked source'] || 0);
    const ready = unreadable ? 'Answer ready. See Research coverage for unreadable links.' : 'Answer ready.';
    status.textContent = discussion.length < discussionLimit ? ready :
      'This discussion has reached 24 questions. Print its summary or start a new question.';
  } catch (error) {
    status.classList.add('error');
    status.textContent = error.message || 'Research request failed. Try again.';
  } finally {
    askButton.disabled = discussion.length >= discussionLimit;
    newQuestion.disabled = printDiscussion.disabled = false;
    uploadControls.disabled = false;
    input.readOnly = sourceInput.readOnly = askButton.disabled;
  }
});

// Browser-native dictation; never submits a research request.
const dictate = document.getElementById('dictate');
const dictationStatus = document.getElementById('dictation-status');
const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
let activeSpeech = null;
function resetSpeech(cancel = false) {
  const session = activeSpeech;
  if (!session) return;
  activeSpeech = null;
  dictate.setAttribute('aria-pressed', 'false');
  dictate.setAttribute('aria-label', 'Start dictation');
  dictate.title = 'Start dictation';
  if (cancel) { try { session.abort(); } catch (_) {} }
}
dictate.addEventListener('click', () => {
  if (activeSpeech) {
    try { activeSpeech.stop(); } catch (_) { resetSpeech(true); }
    return;
  }
  if (input.readOnly || askButton.disabled) return;
  if (!SpeechRecognition) {
    dictationStatus.textContent = 'Browser dictation unavailable. Tap the question field and use your keyboard microphone.';
    input.focus();
    return;
  }
  const prefix = input.value;
  const session = new SpeechRecognition();
  activeSpeech = session;
  session.lang = navigator.language || 'en-US';
  session.continuous = true;
  session.interimResults = true;
  session.onresult = event => {
    if (activeSpeech !== session || input.readOnly) return;
    const spoken = Array.from(event.results).map(result => result[0].transcript).join(' ').trim();
    input.value = (prefix + (prefix && spoken && !/\\s$/.test(prefix) ? ' ' : '') + spoken).slice(0, input.maxLength);
  };
  session.onerror = () => {
    if (activeSpeech !== session) return;
    resetSpeech(true);
    dictationStatus.textContent = 'Dictation unavailable or interrupted. Check microphone permissions or use keyboard dictation.';
  };
  session.onend = () => {
    if (activeSpeech !== session) return;
    resetSpeech();
    dictationStatus.textContent = 'Dictation stopped. Review your question before submitting.';
  };
  try {
    session.start();
    dictate.setAttribute('aria-pressed', 'true');
    dictate.setAttribute('aria-label', 'Stop dictation');
    dictate.title = 'Stop dictation';
    dictationStatus.textContent = 'Listening… Tap the microphone again to stop.';
  } catch (_) {
    resetSpeech(true);
    dictationStatus.textContent = 'Unable to start dictation. Use your keyboard microphone instead.';
  }
});
for (const [node, event] of [[form, 'submit'], [newQuestion, 'click'], [examples, 'click'], [input, 'input'], [window, 'pagehide']]) {
  node.addEventListener(event, () => { resetSpeech(true); dictationStatus.textContent = ''; }, true);
}
