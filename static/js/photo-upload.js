// 사진 원본은 브라우저에서 다시 인코딩하지 않는다.
const form = document.getElementById('photo-upload');
const field = name => form.elements.namedItem(name);
const select = document.getElementById('selection');
const details = document.getElementById('details');
const zone = document.getElementById('drop-zone');
const queue = document.getElementById('queue');
const template = document.getElementById('queue-row');
const submit = form.querySelector('[type=submit]');
const status = document.getElementById('upload-status');
const info = document.getElementById('metadata-status');
const readButton = document.getElementById('read-metadata');
const fileButton = document.getElementById('file-picker');
const originals = document.getElementById('originals');
const login = document.getElementById('login-again');
const limit = Number(form.dataset.maxBytes);
const edited = new Set();
const initialHint = info.textContent;
let entries = [];
let preview = null;
let busy = false;

class LoginRequired extends Error {
    constructor() {
        super('로그인이 만료되었습니다.');
    }
}

async function post(url, body, signal) {
    const response = await fetch(url, {
        method: 'POST', body, signal, headers: { Accept: 'application/json' },
    });
    if (response.redirected || response.status === 401) throw new LoginRequired();
    if (response.status === 413) throw new Error('파일 용량 또는 해상도가 너무 큽니다.');
    if (!response.headers.get('content-type')?.includes('application/json')) {
        throw new Error('서버 응답을 확인할 수 없습니다. 사진 관리에서 저장 여부를 확인해 주세요.');
    }
    const json = await response.json();
    if (!response.ok) {
        const message = json.results?.[0]?.error || json.detail;
        throw new Error(typeof message === 'string' ? message : '입력 내용을 확인해 주세요.');
    }
    return json;
}

function stopPreview() {
    preview?.abort();
    preview = null;
    readButton.hidden = true;
}

function hasManualCoordinates() {
    return !!(field('latitude').value || field('longitude').value);
}

async function readMetadata(file, full = false) {
    stopPreview();
    const isHeaderFormat = /^image\/(jpeg|png)$/i.test(file.type) || /\.(jpe?g|png)$/i.test(file.name);
    if (!full && !isHeaderFormat && file.size > 4 * 1024 * 1024) {
        info.textContent = '큰 파일의 촬영 정보는 업로드할 때 읽습니다. 미리 확인하면 원본을 한 번 더 전송합니다.';
        readButton.hidden = false;
        return;
    }
    const controller = preview = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 20000);
    info.textContent = '촬영 정보 확인 중…';
    const body = new FormData();
    // JPEG·PNG는 앞부분만 먼저 보낸다. 서버는 저장할 때 원본을 다시 확인한다.
    const sample = !full && isHeaderFormat ? file.slice(0, 256 * 1024) : file;
    body.append('file', sample, file.name);
    try {
        const data = await post('/manage/photos/exif', body, controller.signal);
        if (preview !== controller) return;
        for (const key of ['camera', 'taken_at']) {
            if (data[key] && !edited.has(key)) field(key).value = data[key];
        }
        const fillLocation = data.location && !edited.has('location') && !hasManualCoordinates();
        if (fillLocation) field('location').value = data.location;
        if (data.has_gps) {
            info.textContent = 'GPS가 있습니다. 직접 입력한 좌표와 장소를 우선합니다.';
        } else {
            info.textContent = data.has_metadata
                ? '촬영 정보는 있지만 GPS가 없습니다. 원본 파일이나 ZIP을 선택하거나 지도 좌표를 입력해 주세요.'
                : '촬영 정보를 찾지 못했습니다. 원본을 다시 선택하거나 직접 입력해 주세요.';
            readButton.hidden = sample.size === file.size;
        }
    } catch (error) {
        if (preview !== controller) return;
        login.hidden = !(error instanceof LoginRequired);
        info.textContent = login.hidden
            ? '미리 읽지 못했습니다. 업로드할 때 원본에서 다시 확인합니다.'
            : error.message;
        readButton.hidden = !login.hidden;
    } finally {
        clearTimeout(timeout);
        if (preview === controller) preview = null;
    }
}

function mark(entry, text, error = false) {
    const state = entry.row.querySelector('[data-state]');
    state.textContent = text;
    state.classList.toggle('text-red-700', error);
}

function pending() {
    return entries.filter(item => !item.saved && !item.invalid);
}

function updateButton() {
    const count = pending().length;
    submit.disabled = busy || !count;
    if (busy) submit.textContent = '업로드 중…';
    else if (count) submit.textContent = count + (entries.some(item => item.failed) ? '장 다시 시도' : '장 업로드');
    else submit.textContent = entries.some(item => item.saved) ? '업로드 완료' : '업로드';
}

function showSelection() {
    stopPreview();
    info.textContent = initialHint;
    if (entries.length > 1) {
        info.textContent = '입력한 내용은 선택한 사진 모두에 적용합니다. 비워 둔 항목은 각 사진의 EXIF를 사용합니다.';
    } else if (pending().length === 1) {
        readMetadata(entries[0].file);
    }
    updateButton();
}

function showThumbnail(row, file) {
    const image = row.querySelector('[data-preview]');
    const url = URL.createObjectURL(file);
    image.onload = () => URL.revokeObjectURL(url);
    image.onerror = () => {
        image.hidden = true;
        URL.revokeObjectURL(url);
    };
    image.src = url;
    image.hidden = false;
}

function releaseThumbnail(row) {
    const url = row.querySelector('[data-preview]').src;
    if (url) URL.revokeObjectURL(url);
}

function chooseFiles(fileList) {
    if (busy || !fileList.length) return;
    const files = Array.from(fileList);
    if (entries.length) {
        form.reset();
        edited.clear();
        document.getElementById('coordinates').open = false;
    }
    // 같은 파일을 다시 선택해도 change 이벤트가 발생하도록 한다.
    field('files').value = '';
    originals.value = '';
    login.hidden = true;
    status.textContent = '';
    entries.forEach(entry => releaseThumbnail(entry.row));
    queue.replaceChildren();
    entries = files.map(file => {
        const row = template.content.firstElementChild.cloneNode(true);
        const invalid = !file.size || file.size > limit;
        const uploadId = Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('');
        const entry = { file, row, invalid, uploadId };
        const canPreview = /^image\/(jpeg|png|webp)$/i.test(file.type) || /\.(jpe?g|png|webp)$/i.test(file.name);
        if (!invalid && canPreview) showThumbnail(row, file);
        row.querySelector('[data-name]').textContent = file.name;
        row.querySelector('[data-size]').textContent = file.size < 1000000
            ? Math.ceil(file.size / 1000) + ' KB' : (file.size / 1000000).toFixed(1) + ' MB';
        mark(entry, invalid ? (!file.size ? '빈 파일입니다.' : '용량 초과') : '대기 중', invalid);
        const remove = row.querySelector('[data-remove]');
        remove.setAttribute('aria-label', file.name + ' 제외');
        remove.addEventListener('click', () => {
            if (busy) return;
            entries = entries.filter(item => item !== entry);
            releaseThumbnail(row);
            row.remove();
            if (!entries.length) {
                form.reset();
                edited.clear();
            }
            status.textContent = '';
            showSelection();
        });
        queue.append(row);
        return entry;
    });
    showSelection();
}

async function upload(entry, fields) {
    const body = new FormData();
    body.append('files', entry.file, entry.file.name);
    body.append('upload_id', entry.uploadId);
    for (const [name, value] of fields) body.append(name, value);
    mark(entry, '업로드 중…');
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 180000);
    try {
        const result = await post(form.action, body, controller.signal);
        const id = result.results?.[0]?.id;
        if (!id) throw new Error('사진 관리에서 저장 여부를 확인해 주세요.');
        entry.saved = true;
        entry.failed = false;
        entry.file = null;
        const edit = entry.row.querySelector('[data-edit]');
        edit.href = '/manage/photos/' + id + '/edit';
        edit.hidden = false;
        entry.row.querySelector('[data-remove]').hidden = true;
        mark(entry, result.results[0].has_gps ? '저장 완료 · 좌표 있음' : '저장 완료 · GPS 없음');
    } catch (error) {
        entry.failed = true;
        const network = error instanceof TypeError || error.name === 'AbortError';
        mark(entry, network ? '응답을 받지 못했습니다. 이 화면에서 다시 시도해 주세요.' : error.message, true);
        if (error instanceof LoginRequired) login.hidden = false;
    } finally {
        clearTimeout(timeout);
    }
}

form.addEventListener('submit', async event => {
    event.preventDefault();
    if (busy || !pending().length) return;
    const fields = new FormData(form);
    fields.delete('files');
    stopPreview();
    info.textContent = '각 사진의 원본에서 촬영 정보를 확인합니다.';
    login.hidden = true;
    busy = select.disabled = details.disabled = true;
    updateButton();
    try {
        for (const entry of pending()) {
            status.textContent = (entries.indexOf(entry) + 1) + ' / ' + entries.length + '장 처리 중';
            await upload(entry, fields);
            if (!login.hidden) break;
        }
        const count = entries.filter(item => item.saved).length;
        status.textContent = '총 ' + entries.length + '장 중 ' + count + '장 저장 완료';
        info.textContent = count === entries.length
            ? '다른 사진을 선택하면 새 업로드를 시작합니다.'
            : '저장되지 않은 항목을 확인해 주세요. 이미 저장된 사진은 다시 보내지 않습니다.';
    } finally {
        busy = select.disabled = details.disabled = false;
        updateButton();
    }
});

// 이미지 형식으로 제한하지 않아 Android에서도 문서 선택기를 요청할 수 있다.
let useFilePicker = typeof window.showOpenFilePicker === 'function';
fileButton.addEventListener('click', async () => {
    if (busy) return;
    if (!useFilePicker) {
        originals.click();
        return;
    }
    try {
        const handles = await window.showOpenFilePicker({ id: 'anyway-original', multiple: true });
        const files = await Promise.all(handles.map(handle => handle.getFile()));
        chooseFiles(files);
    } catch (error) {
        if (error.name === 'AbortError') return;
        useFilePicker = false;
        status.textContent = '파일 선택기를 열 수 없습니다. 한 번 더 누르면 기본 선택기가 열립니다.';
    }
});
for (const input of [field('files'), originals]) {
    input.addEventListener('change', () => chooseFiles(input.files));
}
details.addEventListener('input', event => {
    edited.add(event.target.name);
    // 다른 좌표를 입력하면 원래 GPS로 자동 조회한 지명은 보내지 않는다.
    if (hasManualCoordinates() && !edited.has('location')) field('location').value = '';
    field('latitude').required = !!field('longitude').value;
    field('longitude').required = !!field('latitude').value;
});
form.addEventListener('reset', () => {
    field('latitude').required = field('longitude').required = false;
});
readButton.addEventListener('click', () => readMetadata(entries[0].file, true));
form.addEventListener('dragover', event => {
    event.preventDefault();
    if (!busy) zone.classList.add('border-neutral-800');
});
form.addEventListener('dragleave', () => zone.classList.remove('border-neutral-800'));
form.addEventListener('drop', event => {
    event.preventDefault();
    zone.classList.remove('border-neutral-800');
    chooseFiles(event.dataTransfer.files);
});
field('files').required = false;
fileButton.hidden = false;
updateButton();
