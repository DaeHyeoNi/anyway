// 태그 변경은 사진 정보 저장과 독립적이다. 페이지를 다시 열지 않아 편집 중인 제목과 설명도 유지된다.
const form = document.getElementById('tag-form');
const photo = document.getElementById('photo-edit');
const input = form.elements.namedItem('ai_tags');
const previous = form.elements.namedItem('previous_tags');
const status = document.getElementById('tag-status');
const buttons = form.querySelectorAll('button');
let busy = false;

function message(text, error = false) {
    status.textContent = text;
    status.hidden = false;
    status.classList.toggle('text-red-700', error);
}

form.addEventListener('submit', async event => {
    event.preventDefault();
    if (busy) return;
    const regenerate = event.submitter?.id === 'regenerate-tags';
    if (regenerate && !confirm('AI 태그를 다시 생성할까요? 성공하면 기존 태그와 작성 중인 태그가 교체됩니다.')) return;
    if (!regenerate && !input.value.trim() && input.defaultValue &&
        !confirm('저장된 태그를 모두 지울까요?')) return;

    const body = new FormData(form);
    if (regenerate) body.delete('ai_tags');
    busy = input.readOnly = true;
    for (const button of buttons) button.disabled = true;
    message(regenerate ? 'AI 태그 생성 중…' : '태그 저장 중…');
    try {
        const response = await fetch(regenerate ? event.submitter.formAction : form.action, {
            method: 'POST', headers: { Accept: 'application/json' }, body,
        });
        if (response.redirected || !response.headers.get('content-type')?.includes('application/json')) {
            message('로그인 상태와 사진 목록을 확인해 주세요.', true);
            return;
        }
        const data = await response.json();
        if (!response.ok || !Array.isArray(data.ai_tags)) {
            message(data.error || '태그를 저장하지 못했습니다.', true);
            return;
        }
        input.defaultValue = input.value = data.ai_tags.join(', ');
        previous.value = JSON.stringify(data.ai_tags);
        message(data.success);
    } catch {
        message('응답을 받지 못했습니다. 현재 태그를 확인한 후 다시 시도해 주세요.', true);
    } finally {
        busy = input.readOnly = false;
        for (const button of buttons) button.disabled = false;
    }
});

photo.addEventListener('submit', event => {
    if (busy) {
        event.preventDefault();
        message('태그 처리가 끝나면 사진 정보를 저장해 주세요.');
        status.scrollIntoView({ block: 'center' });
    } else if (input.value !== input.defaultValue &&
               !confirm('아직 저장하지 않은 태그가 있습니다. 태그 변경을 버리고 사진 정보만 저장할까요?')) {
        event.preventDefault();
        input.focus();
    }
});
