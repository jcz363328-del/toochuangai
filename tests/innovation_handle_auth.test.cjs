const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function fixture() {
    const values = new Map();
    const navigations = [];
    const messages = [];
    const context = {
        window: {location: {origin: 'https://example.test', assign: url => navigations.push(url)}},
        sessionStorage: {
            setItem: (key, value) => values.set(key, value),
            getItem: key => values.get(key), removeItem: key => values.delete(key)
        },
        InnovationApp: {showMessage: text => messages.push(text)}, URL, Date
    };
    vm.runInNewContext(fs.readFileSync('innovation/static/js/handle_auth.js', 'utf8'), context);
    return {auth: context.window.InnovationHandleAuth, context, values, navigations, messages};
}

const data = {innovation_id: '7', flow_id: '42', status: '进行中', handler_notes: '同意执行',
    score: 'D', operation_type: '采纳，暂缓执行', project_responsible: '负责人',
    expected_completion_date: '2026-12-10'};
const expired = {response: {status: 401, data: {auth_url: '/feishu/auth?next=/innovation/api/handle_innovation'}}};

test('expired login preserves the form and returns to a GET page without resubmitting', () => {
    const {auth, navigations} = fixture();
    assert.equal(auth.recover(expired, data, 'ou_seven'), true);
    assert.equal(new URL(navigations[0]).searchParams.get('next'), '/innovation/manage?resume_handle=1');
    assert.equal(JSON.stringify(auth.take('ou_seven')), JSON.stringify(data));
    assert.equal(auth.take('ou_seven'), null);
});

test('old anonymous page can restore after login but another known user cannot take the draft', () => {
    const {auth} = fixture();
    auth.save(data, '');
    assert.equal(auth.take('ou_seven').handler_notes, data.handler_notes);
    auth.save(data, 'ou_seven');
    assert.equal(auth.take('ou_other'), null);
});

test('stale and malformed drafts are cleared', () => {
    const {auth, values} = fixture();
    values.set(auth.key, JSON.stringify({data, savedAt: Date.now() - 31 * 60 * 1000}));
    assert.equal(auth.take('ou_seven'), null);
    values.set(auth.key, 'broken');
    assert.equal(auth.take('ou_seven'), null);
    assert.equal(values.has(auth.key), false);
});

test('department rejection and external auth URL do not redirect or save', () => {
    const {auth, navigations, values} = fixture();
    assert.equal(auth.recover({response: {status: 403, data: {auth_url: '/feishu/auth'}}}, data, ''), false);
    assert.equal(auth.recover({response: {status: 401, data: {auth_url: 'https://other.test/feishu/auth'}}}, data, ''), false);
    assert.equal(navigations.length, 0);
    assert.equal(values.size, 0);
});

test('storage denial keeps the current form and does not navigate away', () => {
    const {auth, context, navigations, messages} = fixture();
    context.sessionStorage.setItem = () => { throw new Error('blocked'); };
    assert.equal(auth.recover(expired, data, ''), true);
    assert.equal(navigations.length, 0);
    assert.equal(messages.length, 1);
});
