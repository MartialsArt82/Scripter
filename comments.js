'use strict';

const commentPanel = document.querySelector('#comment-panel');
const commentList = document.querySelector('#comment-list');
const showResolvedComments = document.querySelector('#show-resolved-comments');
const { commentColors } = appearance;
let visibleAnchorIds = new Set();

function activeComments() {
  return chapter().comments || [];
}

function commentAnchors() {
  return [...editor.querySelectorAll('span[data-comment-id]')];
}

function updateCommentMarkers() {
  const comments = new Map(activeComments().map(comment => [comment.id, comment]));
  const anchored = new Set();
  for (const span of commentAnchors()) {
    const comment = comments.get(span.dataset.commentId);
    if (comment && span.textContent.trim()) {
      anchored.add(comment.id);
      if (!comment.resolved || showResolvedComments.checked) {
        span.dataset.commentColor = comment.color;
        continue;
      }
    }
    delete span.dataset.commentColor;
  }
  return anchored;
}

const commentPrintColors = {
  yellow: '#f8e29e', blue: '#c9e6f4', rose: '#f8d3df',
  green: '#ceebc9', orange: '#ffdec3', violet: '#e9daf7'
};

function chapterPrintHtml(html = editor.innerHTML, comments = activeComments(), showResolved = showResolvedComments.checked) {
  const template = document.createElement('template');
  template.innerHTML = sanitize(html, true);
  const colors = new Map(comments
    .filter(comment => !comment.resolved || showResolved)
    .map(comment => [comment.id, comment.color]));
  for (const mark of template.content.querySelectorAll('[data-comment-id]')) {
    const color = colors.get(mark.dataset.commentId);
    if (Object.hasOwn(commentPrintColors, color) && !mark.style.backgroundColor) {
      mark.style.backgroundColor = commentPrintColors[color];
    }
    mark.removeAttribute('data-comment-id');
  }
  return template.innerHTML;
}

function refreshCommentAnchors() {
  if (!activeComments().length) return;
  const anchored = updateCommentMarkers();
  if (anchored.size !== visibleAnchorIds.size || [...anchored].some(id => !visibleAnchorIds.has(id))) {
    renderComments(anchored);
  }
}

function renderComments(anchored = updateCommentMarkers()) {
  visibleAnchorIds = anchored;
  const all = activeComments();
  commentPanel.hidden = !all.length;
  const shown = all.filter(comment => !comment.resolved || showResolvedComments.checked);
  commentList.innerHTML = shown.map(comment => {
    const detached = !anchored.has(comment.id);
    return `<article class="comment-thread" data-thread-id="${comment.id}" data-comment-color="${comment.color}">
      <button type="button" class="comment-quote" data-comment-action="jump" ${detached ? 'disabled' : ''} title="${esc(t("Zur Textstelle"))}">${esc(comment.quote)}</button>
      ${detached ? `<small>${esc(t("Markierte Textstelle entfernt"))}</small>` : ''}
      <p class="comment-message">${esc(comment.body)}</p>
      ${comment.replies.map(reply => `<p class="comment-reply">${esc(reply)}</p>`).join('')}
      <div class="comment-actions">
        <button type="button" class="text-button" data-comment-action="reply">${esc(t("Antworten"))}</button>
        <button type="button" class="text-button" data-comment-action="resolve">${esc(t(comment.resolved ? "Wieder öffnen" : "Erledigen"))}</button>
      </div>
    </article>`;
  }).join('') || `<p class="comment-empty">${esc(t("Keine offenen Kommentare"))}</p>`;
}

function showComment(id) {
  if (mobile && document.body.dataset.mobilePanel !== 'tools') toggleMobilePanel('tools');
  document.body.classList.remove('focus');
  const card = [...commentList.children].find(entry => entry.dataset.threadId === id);
  card?.scrollIntoView({ block: 'nearest' });
  card?.querySelector('[data-comment-action="reply"]')?.focus({ preventScroll: true });
}

function markCommentRange(range, id) {
  const walker = document.createTreeWalker(editor, NodeFilter.SHOW_TEXT);
  const fragments = [];
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (!range.intersectsNode(node)) continue;
    const start = node === range.startContainer ? range.startOffset : 0;
    const end = node === range.endContainer ? range.endOffset : node.length;
    if (end > start) fragments.push({ node, start, end });
  }
  for (const { node, start, end } of fragments) {
    const part = document.createRange();
    part.setStart(node, start);
    part.setEnd(node, end);
    const marker = document.createElement('span');
    marker.dataset.commentId = id;
    part.surroundContents(marker);
  }
  return fragments.length > 0;
}

const addComment = document.querySelector('#add-comment');
addComment.onmousedown = event => event.preventDefault();
addComment.onclick = () => {
  if (!state) return;
  const last = selectionInEditor() || (selection?.chapter === chapter().id && selection.range);
  if (!last || !editor.contains(last.commonAncestorContainer) || !last.toString().trim()) {
    toast(t("Markiere zuerst eine Textstelle im Manuskript."));
    return;
  }
  const range = last.cloneRange();
  const id = crypto.randomUUID();
  const quote = range.toString().trim().replace(/\s+/gu, ' ').slice(0, 400);
  const colors = Object.entries(commentColors).map(([color, label]) => option(color, t(label))).join('');
  openModal(t("Kommentar hinzufügen"), `<blockquote class="comment-source">${esc(quote)}</blockquote>`
    + field(t("Markierungsfarbe"), `<select name="color">${colors}</select>`)
    + field(t("Kommentar"), '<textarea name="body" rows="4" maxlength="4000" required autofocus></textarea>'), data => {
    const body = String(data.get('body')).trim();
    if (!body) throw new Error(t("Gib einen Kommentar ein."));
    if (!markCommentRange(range, id)) throw new Error(t("Markiere zuerst eine Textstelle im Manuskript."));
    (chapter().comments ??= []).push({ id, quote, body, color: data.get('color'), resolved: false, replies: [] });
    selection = null;
    edited();
    renderComments();
    modal.close();
    showComment(id);
    return false;
  });
};

showResolvedComments.onchange = () => renderComments();
commentList.onclick = event => {
  const button = event.target.closest('[data-comment-action]');
  const id = button?.closest('[data-thread-id]').dataset.threadId;
  const comment = activeComments().find(entry => entry.id === id);
  if (!comment) return;
  if (button.dataset.commentAction === 'jump') {
    const anchor = commentAnchors().find(span => span.dataset.commentId === id && span.textContent.trim());
    if (!anchor) return;
    closeMobilePanels();
    anchor.scrollIntoView({ block: 'center' });
    editor.focus({ preventScroll: true });
    const target = document.createRange();
    target.selectNodeContents(anchor);
    getSelection().removeAllRanges();
    getSelection().addRange(target);
    return;
  }
  if (button.dataset.commentAction === 'resolve') {
    comment.resolved = !comment.resolved;
    edited();
    renderComments();
    return;
  }
  openModal(t("Auf Kommentar antworten"), field(t("Antwort"),
    '<textarea name="reply" rows="4" maxlength="4000" required autofocus></textarea>'), data => {
    const reply = String(data.get('reply')).trim();
    if (!reply) throw new Error(t("Gib eine Antwort ein."));
    comment.replies.push(reply);
    queueSave();
    renderComments();
  });
};
document.querySelector('#manuscript').addEventListener('click', event => {
  const marker = event.target.closest('[data-comment-color][data-comment-id]');
  if (marker && getSelection()?.isCollapsed) showComment(marker.dataset.commentId);
});
