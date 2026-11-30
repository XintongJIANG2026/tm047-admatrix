type ArtworkKind = 'ledger' | 'budget'
const artworks: Record<ArtworkKind, { name: string; version: number; alt: string }> = {
  ledger: { name: 'pearl-connections', version: 3, alt: '透明琉璃与银线连接的产品概念插画，不表示真实数据或业绩' },
  budget: { name: 'champagne-balance', version: 3, alt: '香槟色光学平衡装置的概念插画，不表示预算推荐或收益' },
}
export default function EditorialArtwork({ kind }: { kind: ArtworkKind }) {
  const image = artworks[kind]
  const file = `/art/${image.name}-v${image.version}`
  return <figure className={`editorial-art art-${kind}`}><picture><source media="(max-width: 760px)" srcSet={`${file}-square.webp`} type="image/webp" /><source media="(max-width: 760px)" srcSet={`${file}-square.png`} /><source srcSet={`${file}-wide.webp`} type="image/webp" /><img src={`${file}-wide.png`} alt={image.alt} loading="eager" width={1536} height={512} /></picture></figure>
}
