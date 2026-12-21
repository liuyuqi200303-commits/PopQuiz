export const levels = {
  weak: "薄弱",
  developing: "巩固中",
  proficient: "已掌握",
  insufficient: "样本不足",
};

export type Mastery = keyof typeof levels;

export interface TopicProfile {
  goal: string;
  focus: string;
  topic: string;
  attempts: number;
  correct: number;
  accuracy: number;
  recent_attempts: number;
  recent_accuracy: number;
  mastery: Mastery;
  trend: "up" | "down" | "stable" | null;
  last_practiced_at: string;
}

export interface KnowledgeProfile {
  graded_attempts: number;
  correct: number;
  accuracy: number | null;
  topics: TopicProfile[];
}

const priority = Object.keys(levels);
const percent = new Intl.NumberFormat("zh-CN", { style: "percent", maximumFractionDigits: 1 });

export function accuracyLabel(value: number | null) {
  return value === null ? "—" : percent.format(value);
}

export function topicList(topics: TopicProfile[], query: string, level: Mastery | "all") {
  const term = query.trim().toLowerCase();
  const matches = topics.filter(({ goal, focus, topic }) =>
    [goal, focus, topic].some(text => text.toLowerCase().includes(term)));
  const counts = { all: matches.length, weak: 0, developing: 0, proficient: 0, insufficient: 0 };
  for (const item of matches) counts[item.mastery]++;
  const rows = matches.filter(item => level === "all" || item.mastery === level);
  rows.sort((a, b) => priority.indexOf(a.mastery) - priority.indexOf(b.mastery)
    || a.recent_accuracy - b.recent_accuracy);
  return { counts, rows };
}
