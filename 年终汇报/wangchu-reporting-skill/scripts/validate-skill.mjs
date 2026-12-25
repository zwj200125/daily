#!/usr/bin/env node
/**
 * Skill 结构校验。
 * 用法：node scripts/validate-skill.mjs
 * 退出码：0 = 全部通过，1 = 存在失败项。
 */
import { readFileSync, existsSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const REQUIRED_SECTIONS = ['核心命题', '工作流', '输出', '自检清单'];
const TRIGGER_WORDS = ['汇报', '述职', '年终总结'];
const SKILL_DIR = 'skill';

export function validateSkill(root = process.cwd()) {
  const checks = [];
  const add = (name, ok, detail) => checks.push({ name, ok, detail });

  const skillPath = join(root, SKILL_DIR, 'SKILL.md');
  if (!existsSync(skillPath)) {
    add('SKILL.md 存在', false, `缺少 ${SKILL_DIR}/SKILL.md`);
    return { checks, ok: false };
  }

  const skill = readFileSync(skillPath, 'utf8');
  const sizeKb = Buffer.byteLength(skill, 'utf8') / 1024;
  add('SKILL.md 体积', sizeKb <= 20, `${sizeKb.toFixed(1)} KB（上限 20 KB）`);

  const frontmatter = skill.match(/^---\r?\n([\s\S]*?)\r?\n---/);
  add('frontmatter', Boolean(frontmatter), frontmatter ? '已找到 --- 包裹的元信息' : '缺少 frontmatter');
  if (frontmatter) {
    const meta = frontmatter[1];
    const name = (meta.match(/^name:\s*(.+)$/m) || [])[1]?.trim();
    const description = (meta.match(/^description:\s*([\s\S]*?)(?=^[a-zA-Z-]+:|$)/m) || [])[1]?.trim();
    add('name 字段', name === 'wangchu-reporting', `name=${name || '缺失'}`);
    const descOk = Boolean(description) && description.length >= 30 && description.length <= 1024;
    add('description 字段', descOk, `${description ? description.length : 0} 字符（30–1024）`);
    const hasTriggerWord = TRIGGER_WORDS.some((word) => (description || '').includes(word));
    add('description 触发词', hasTriggerWord, hasTriggerWord ? '包含汇报/述职/年终总结' : '缺少核心触发词');
  }

  for (const section of REQUIRED_SECTIONS) {
    add(`章节「${section}」`, skill.includes(section), skill.includes(section) ? '存在' : '缺失');
  }

  const evalPath = join(root, 'evals', 'evals.json');
  if (!existsSync(evalPath)) {
    add('evals.json 存在', false, '缺少 evals/evals.json');
  } else {
    try {
      const data = JSON.parse(readFileSync(evalPath, 'utf8'));
      const cases = Array.isArray(data.cases) ? data.cases : [];
      add('eval 用例数量', cases.length >= 12, `${cases.length} 条（至少 12 条）`);
      const ids = cases.map((c) => c.id);
      add('eval id 唯一', new Set(ids).size === ids.length, `${new Set(ids).size}/${ids.length} 唯一`);
      const countType = (type) => cases.filter((c) => c.type === type).length;
      add('触发正例', countType('trigger_positive') >= 3, `${countType('trigger_positive')} 条`);
      add('触发负例', countType('trigger_negative') >= 3, `${countType('trigger_negative')} 条`);
      add('行为用例', countType('behavior') >= 3, `${countType('behavior')} 条`);
      add('对抗用例', countType('adversarial') >= 1, `${countType('adversarial')} 条`);
      add('通过阈值', typeof data.pass_threshold === 'number', `pass_threshold=${data.pass_threshold}`);
    } catch (error) {
      add('evals.json 解析', false, error.message);
    }
  }

  const readmePath = join(root, 'README.md');
  if (!existsSync(readmePath)) {
    add('README.md 存在', false, '缺少 README.md');
  } else {
    const readme = readFileSync(readmePath, 'utf8');
    const imageRefs = [...readme.matchAll(/(?:src="|]\()(assets\/[^")]+)/g)].map((m) => m[1]);
    const unique = [...new Set(imageRefs)];
    add('README 插图引用', unique.length >= 3, `引用 ${unique.length} 张 assets 图片（至少 3 张）`);
    const missing = unique.filter((ref) => !existsSync(join(root, ref)));
    add('README 插图文件存在', missing.length === 0, missing.length ? `缺失：${missing.join(', ')}` : '全部存在');
  }

  return { checks, ok: checks.every((c) => c.ok) };
}

function print(result) {
  console.log('\nSkill 结构校验');
  console.log('-'.repeat(52));
  for (const c of result.checks) {
    console.log(`${c.ok ? 'PASS' : 'FAIL'}  ${c.name.padEnd(16, ' ')} ${c.detail}`);
  }
  console.log('-'.repeat(52));
  console.log(result.ok ? '结构校验通过' : '结构校验失败');
}

const isMain = process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url;
if (isMain) {
  const result = validateSkill();
  print(result);
  process.exit(result.ok ? 0 : 1);
}
