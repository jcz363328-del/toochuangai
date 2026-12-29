import type { DirectoryField } from './DirectorySettings';

export const shortNames: Record<string, string> = { M: '年龄', N: '种族', O: '肤色', G: '职业', H: '国家' };

// Keep comparison close to research_people.norm. The server rechecks under the dictionary lock.
export const tagKey = (text: string) =>
  text.normalize('NFKC').toLowerCase().replace(/ß/g, 'ss').replace(/[^\p{L}\p{N}]/gu, '');

export function indexTags(tags: DirectoryField[]) {
  return tags.map(tag => ({
    tag,
    names: [tag.label, ...tag.aliases].map(tagKey),
    code: tagKey(tag.code),
    short: tagKey(shortNames[tag.code] || ''),
    section: tagKey(tag.section_name),
    options: tag.options.map(tagKey),
  }));
}

type Entry = ReturnType<typeof indexTags>[number];

function inOrder(text: string, query: string) {
  let start = 0;
  for (const char of query) {
    const at = text.indexOf(char, start);
    if (at < 0) return false;
    start = at + char.length;
  }
  return true;
}

function match(entry: Entry, key: string) {
  const { tag, names, options, code, section } = entry;
  if (names[0] === key) return { rank: 0 };
  if (names[0].includes(key)) return { rank: 1 };
  if (entry.short.includes(key)) return { rank: 1, hint: '展示列 · ' + shortNames[tag.code] };
  if (code === key) return { rank: 2, hint: '字段代码 · ' + tag.code };
  const alias = names.findIndex(name => name.includes(key));
  if (alias > 0) return { rank: 3, hint: '同义问法 · ' + tag.aliases[alias - 1] };
  const option = options.findIndex(value => value.includes(key));
  if (option >= 0) return { rank: 4, hint: '标签选项 · ' + tag.options[option] };
  if (section.includes(key)) return { rank: 5 };
  if (key.length < 2) return;
  const fuzzy = names.findIndex(name => inOrder(name, key));
  if (fuzzy === 0) return { rank: 6 };
  if (fuzzy > 0) return { rank: 7, hint: '同义问法 · ' + tag.aliases[fuzzy - 1] };
  const value = options.findIndex(option => inOrder(option, key));
  if (value >= 0) return { rank: 8, hint: '标签选项 · ' + tag.options[value] };
}

export function searchTags(index: Entry[], query: string) {
  const key = tagKey(query);
  const terms = query.split(/\s+/).map(tagKey).filter(Boolean);
  return index.flatMap(entry => {
    const { tag } = entry;
    const hit = key ? match(entry, key) : { rank: 0, hint: undefined };
    if (hit) return [{ tag, ...hit }];
    if (terms.length < 2) return [];
    const hits = terms.map(term => match(entry, term));
    if (hits.some(hit => !hit)) return [];
    return [{ tag, rank: 9, hint: hits.find(hit => hit?.hint)?.hint }];
  }).sort((a, b) => a.rank - b.rank);
}

// Only names and approved aliases reserve a name. Option values may be shared across fields.
export function checkTagName(index: Entry[], label: string, aliases: string[]) {
  const name = tagKey(label);
  const proposed = new Set([name, ...aliases.map(tagKey)].filter(Boolean));
  const conflict = index.find(entry => entry.names.some(key => proposed.has(key)));
  if (conflict) {
    const key = conflict.names.find(value => proposed.has(value))!;
    return { conflict: conflict.tag, source: key === name ? '标签名称' : '同义问法', similar: [] };
  }
  const similar = name.length < 2 ? [] : index.filter(entry =>
    entry.short === name || entry.names.some(key => inOrder(key, name) || (key.length >= 2 && name.includes(key)))
  ).slice(0, 3).map(entry => entry.tag);
  return { similar };
}
