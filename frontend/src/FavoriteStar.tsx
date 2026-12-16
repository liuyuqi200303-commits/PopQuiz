export function FavoriteStar({ saved, busy, onClick }: { saved: boolean; busy: boolean; onClick: () => void }) {
  const label = saved ? "取消收藏" : "收藏题目";
  return <button type="button" className="favorite-star" title={label} aria-label={label}
    aria-pressed={saved} disabled={busy} onClick={onClick}>
    <span aria-hidden="true">{saved ? "★" : "☆"}</span>
  </button>;
}
