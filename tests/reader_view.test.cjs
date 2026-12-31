// Run with node --test tests/reader_view.test.cjs. No browser or network needed.
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {test} = require('node:test');
const vm = require('node:vm');

test('responsive override, day boundaries, and copying the displayed language', async () => {
  const element = () => ({
    hidden: false, children: [], addEventListener(){}, setAttribute(){}, focus(){},
    append(...items){ this.children.push(...items); },
  });
  const elements = new Map();
  const media = {matches: true, addEventListener(){}};
  let copied;
  const context = vm.createContext({
    document: {
      querySelector(selector){
        if (!elements.has(selector)) elements.set(selector, element());
        return elements.get(selector);
      },
      createElement: element,
    },
    matchMedia: () => media,
    navigator: {clipboard: {writeText: async value => {copied = value;}}},
  });
  const html = readFileSync(require('node:path').join(__dirname, '../app/reader.html'), 'utf8');
  vm.runInContext(html.split('<script>')[1].split('</script>')[0].replace(/loadChannels\(\);\s*$/, ''), context);
  const chat = elements.get('#chat-messages'), table = elements.get('.table-scroll');
  const toggle = elements.get('#switch-view');
  assert.equal(table.hidden, true);
  assert.equal(toggle.textContent, 'עבור לתצוגת מחשב');
  toggle.onclick();
  assert.equal(chat.hidden, true);
  assert.equal(toggle.textContent, 'עבור לתצוגת נייד');
  toggle.onclick();
  assert.equal(chat.hidden, false);
  vm.runInContext(`
    const row = {sent_at:'2026-01-01T22:30:00Z', translated_text:'שלום', original_text:'مرحبا'};
    appendChat([row]);
    appendChat([{...row, sent_at:'2026-01-01T22:10:00Z'}, {...row, sent_at:'2026-01-01T21:50:00Z'}]);
  `, context);
  assert.deepEqual(chat.children.map(x => x.className), ['chat-day','chat-item','chat-item','chat-day','chat-item']);
  const [meta, bubble, actions] = chat.children[1].children;
  assert.equal(meta.children[0].textContent, '00:30');
  assert.equal(bubble.textContent, 'שלום');
  assert.equal(actions.hidden, true);
  bubble.onclick();
  const [copy, language] = actions.children;
  await copy.onclick();
  assert.equal(copied, 'שלום');
  language.onclick();
  assert.equal(bubble.textContent, 'مرحبا');
  bubble.onclick();
  assert.equal(language.textContent, 'הצג תרגום בעברית');
  await copy.onclick();
  assert.equal(copied, 'مرحبا');
  language.onclick();
  assert.equal(bubble.textContent, 'שלום');
  vm.runInContext(`
    picker.value = 'all';
    channelUsernames.set('-10012345', 'ExampleChannel');
    const linked = {...row, source_chat_id:'-10012345', source_message_id:'42'};
    if (originalMessageLink(linked).href !== 'https://t.me/ExampleChannel/42') throw Error('public link');
    picker.value = 'important';
    channelUsernames.clear();
    if (originalMessageLink(linked).href !== 'https://t.me/c/12345/42') throw Error('private link');
    if (originalMessageLink({...linked, source_message_id:'0'})) throw Error('invalid message');
    picker.value = '-10012345';
    if (originalMessageLink(linked)) throw Error('single channel');
  `, context);
});
