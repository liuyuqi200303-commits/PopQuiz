import assert from "node:assert/strict";
import test from "node:test";
import { accuracyLabel, topicList } from "../src/profile.ts";

const topics = [
  { goal: "Python", focus: "基础", topic: "字典", mastery: "insufficient", recent_accuracy: 0 },
  { goal: "Python", focus: "进阶", topic: "字典", mastery: "weak", recent_accuracy: 0.4 },
  { goal: "英语", focus: "词汇", topic: "IELTS", mastery: "weak", recent_accuracy: 0.2 },
];

test("未作答和全部答错分开显示", () => {
  assert.equal(accuracyLabel(null), "—");
  assert.equal(accuracyLabel(0), "0%");
  assert.equal(accuracyLabel(2 / 3), "66.7%");
  assert.equal(topicList([], "", "all").counts.all, 0);
});

test("薄弱优先，样本不足不按低分排序，保留原数据顺序", () => {
  const original = [...topics];
  assert.deepEqual(topicList(topics, "", "all").rows, [original[2], original[1], original[0]]);
  assert.deepEqual(topics, original);
});

test("搜索目标、方向和标签，分组计数不受等级切换影响", () => {
  const { rows, counts } = topicList(topics, " python ", "weak");
  assert.deepEqual(rows, [topics[1]]);
  assert.deepEqual(counts, { all: 2, insufficient: 1, weak: 1, developing: 0, proficient: 0 });
  assert.deepEqual(topicList(topics, "基础", "all").rows, [topics[0]]);
  assert.deepEqual(topicList(topics, "ielts", "all").rows, [topics[2]]);
  assert.deepEqual(topicList(topics, "字典", "proficient").rows, []);
});
