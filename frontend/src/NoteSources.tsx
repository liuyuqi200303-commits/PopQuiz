export function NoteSources({ sources, evidence, extension }: {
  sources?: string[]; evidence?: [string, string][]; extension?: string;
}) {
  return <>
    {evidence?.length ? <><h3>笔记原文依据</h3><ul>{evidence.map(([source, quote], index) =>
      <li key={index}>{source}<p>{quote}</p></li>)}</ul></> : Boolean(sources?.length) &&
      <><h3>出题资料</h3><ul>{sources?.map(source => <li key={source}>{source}</li>)}</ul></>}
    {extension && <><h3>模型补充说明（不参与判分）</h3><p>{extension}</p></>}
  </>;
}
