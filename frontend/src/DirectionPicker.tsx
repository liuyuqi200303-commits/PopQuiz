interface Props {
  options: string[];
  focus: string;
  customSelected: boolean;
  disabled: boolean;
  canSuggest: boolean;
  loading: boolean;
  error: string;
  onSuggest: () => void;
  onSelect: (focus: string) => void;
  onCustom: (value: string) => void;
}

export function DirectionPicker({
  options, focus, customSelected, disabled, canSuggest, loading, error, onSuggest, onSelect, onCustom,
}: Props) {
  return (
    <fieldset className="direction" disabled={disabled}>
      <legend>学习方向</legend>
      <button type="button" className="secondary" onClick={onSuggest} disabled={!canSuggest || loading}>
        {loading ? "正在获取…" : "获取 3 个推荐方向"}
      </button>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="direction-options">
        {options.map(option => (
          <label key={option}>
            <input type="radio" name="direction" checked={!customSelected && focus === option}
              onChange={() => onSelect(option)} />
            <span>{option}</span>
          </label>
        ))}
        <label>
          <input type="radio" name="direction" checked={customSelected}
            onChange={() => onCustom(customSelected ? focus : "")} />
          <span>自定义方向</span>
        </label>
      </div>
      {customSelected && <input
        className="custom-direction" aria-label="自定义学习方向" type="text"
        maxLength={80} value={focus} onChange={event => onCustom(event.target.value)}
        placeholder="例如：练习用具体例子支撑观点"
      />}
    </fieldset>
  );
}
