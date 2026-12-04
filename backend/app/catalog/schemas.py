"""Answers of the public catalog API in the storefront's shapes (src/types/catalog.ts); camelCase on the wire.

The storefront generates its TypeScript types from the OpenAPI schema of these models (openapi-typescript).
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

CardType = Literal['standard', 'equipment', 'other']
Match = Literal['catalogNumber', 'cas', 'formula', 'name', 'brand']


class Out(BaseModel):
    model_config = ConfigDict(extra='ignore')


class BrandRef(Out):
    slug: str
    name: str
    logo: str | None = None
    # The brand has a published page /brands/<slug>/: the storefront links only those (03.11.2026).
    page: bool = False


class PackagingOut(Out):
    id: str
    label: str
    catalogNumber: str | None = None


class ImageOut(Out):
    src: str
    alt: str
    kind: Literal['photo', 'structure']


class SubstanceLink(Out):
    slug: str
    role: Literal['api', 'impurity', 'metabolite', 'labeled']


class ProductIdentity(Out):
    manufacturer: str
    supplyChannel: str
    canonicalSlug: str
    identifierAliases: list[str]
    sourceUrl: str


class ProductPreview(Out):
    id: str
    slug: str
    cardType: CardType
    name: str
    brand: BrandRef
    catalogNumber: str
    cas: str | None = None
    categorySlug: str
    packagings: list[PackagingOut]
    customPackaging: bool
    image: ImageOut | None = None
    discontinued: bool = False
    # «В наличии» — our stock or a supplier's we buy from (app.catalog.competitors); «Под заказ» — the rest.
    availability: Literal['on_order', 'in_stock'] = 'on_order'
    substance: SubstanceLink | None = None
    attributes: dict[str, list[str]] = Field(default_factory=dict)
    popularity: int = 0
    identity: ProductIdentity | None = None


class FacetValue(Out):
    value: str
    label: str
    count: int
    selected: bool


class Facet(Out):
    key: str
    values: list[FacetValue]


class CatalogListing(Out):
    items: list[ProductPreview]
    total: int
    page: int
    pageSize: int
    pageCount: int
    facets: list[Facet]


class CountOut(Out):
    count: int


class CategoryBrand(BrandRef):
    count: int


class CategoryNode(Out):
    slug: str
    path: str
    nameRu: str
    nameEn: str | None = None
    shortRu: str | None = None
    shortEn: str | None = None
    # A translated category gets hreflang and the English Sitemap (EN-05).
    hasEn: bool = False
    updatedAt: str = ''
    children: list['CategoryNode'] = Field(default_factory=list)


class CasRef(Out):
    """A substance page by CAS number (/cas/<cas>/), as a link."""
    cas: str
    name: str
    offers: int
    # Our own Russian name (setting cas_names_ru), when there is one.
    nameRu: str | None = None


class CategoryOut(Out):
    path: str
    nameRu: str
    nameEn: str | None = None
    cardType: CardType
    facets: list[str]
    isIndexed: bool
    # CategoryContent of the storefront, per language; «en» is absent until translated (EN-05).
    content: dict[str, Any]
    updatedAt: str
    # CAS pages of the category's substances with the most offers (the «Вещества» block).
    casPages: list[CasRef] = Field(default_factory=list)


class SuggestItem(Out):
    id: str
    slug: str
    name: str
    brand: str
    catalogNumber: str
    cas: str | None = None
    formula: str | None = None
    cardType: CardType
    match: Match


class SuggestSubstance(Out):
    slug: str
    name: str
    nameEn: str


class LinkOut(Out):
    name: str
    href: str


class SuggestBrand(Out):
    slug: str
    name: str


class CasPageLink(Out):
    """A substance page by CAS (/cas/<cas>/) offered in the search: all variants of the substance."""
    cas: str
    name: str
    offers: int
    # Our own Russian name (setting cas_names_ru), when there is one.
    nameRu: str | None = None


class SuggestResult(Out):
    query: str
    corrected: str | None = None
    items: list[SuggestItem]
    total: int
    substances: list[SuggestSubstance]
    categories: list[LinkOut]
    brands: list[SuggestBrand]
    casPages: list[CasPageLink] = []
    # A whole CAS with a wrong check digit and nothing found: the buyer is told to check the number.
    casTypo: bool = False


class SearchFacets(Out):
    brand: list[FacetValue]
    category: list[FacetValue]


class SearchPageResult(Out):
    query: str
    corrected: str | None = None
    items: list[ProductPreview]
    total: int
    page: int
    pageCount: int
    facets: SearchFacets
    casPages: list[CasPageLink] = []
    casTypo: bool = False


class BatchCandidate(Out):
    id: str
    slug: str
    name: str
    brand: BrandRef
    catalogNumber: str
    cas: str | None = None
    categorySlug: str
    packagings: list[PackagingOut]
    customPackaging: bool
    cardType: CardType
    identity: ProductIdentity | None = None
    # A fuzzy singleton still requires a person's choice. A matched packaging is an identifier match,
    # never a guess based on its position in the product's packagings array.
    match: Literal['catalogNumber', 'cas', 'name'] = 'name'
    matchedPackagingId: str | None = None
    matchedCatalogNumber: str | None = None


class BatchLine(Out):
    line: str
    query: str
    quantity: int
    status: Literal['exact', 'multiple', 'none']
    candidates: list[BatchCandidate]


class BatchIn(BaseModel):
    lines: list[str] = Field(max_length=1000)
    lang: Literal['ru', 'en'] = 'ru'


class BatchOut(Out):
    lines: list[BatchLine]
    # Lines beyond the limit of 200 (SRCH-09) are not matched.
    truncated: bool = False


class DocumentOut(Out):
    type: str
    lang: str
    titleRu: str | None = None
    titleEn: str | None = None
    href: str | None = None


class ProductDetailOut(ProductPreview):
    nameRu: str | None = None
    synonyms: list[str] = Field(default_factory=list)
    altCas: list[str] = Field(default_factory=list)
    formula: str | None = None
    molecularWeight: str | None = None
    iupacName: str | None = None
    purity: str | None = None
    storage: str | None = None
    shipping: str | None = None
    dangerousGoods: bool | None = None
    # {"ru": {"description": [...], "specs": [...], "faq": [...], "monograph": ...}, "en": {...}}
    texts: dict[str, Any]
    uniqueDescription: bool
    documents: list[DocumentOut]
    completeness: int
    indexable: bool
    availability: Literal['on_order', 'in_stock']
    # Title and Description written by hand in the admin panel (SEO-02): {"ru": {"title", "description"}, "en": …}.
    seo: dict[str, Any] = Field(default_factory=dict)
    updatedAt: str


class BreadcrumbCategory(Out):
    slug: str
    name: str
    href: str


class SubstanceOut(Out):
    slug: str
    nameRu: str
    nameEn: str
    cas: str | None = None
    formula: str | None = None
    molecularWeight: str | None = None
    synonyms: list[str] = Field(default_factory=list)
    # {"ru": {"description": [...]}, "en": {"description": [...], "synonyms": [...]}}
    content: dict[str, Any] = Field(default_factory=dict)


class ProductPage(Out):
    # Set instead of the page when the address changed (URL-03): the storefront answers 301.
    moved: str | None = None
    product: ProductDetailOut | None = None
    categories: list[BreadcrumbCategory] = Field(default_factory=list)
    substance: SubstanceOut | None = None
    sameSubstance: list[ProductPreview] = Field(default_factory=list)
    sameSubstanceTotal: int = 0
    analogues: list[ProductPreview] = Field(default_factory=list)
    accessories: list[ProductPreview] = Field(default_factory=list)
    # Every offer of the product's CAS number on one page, when there is one.
    casPage: CasRef | None = None


class CasPageOut(CasRef):
    synonyms: list[str] = Field(default_factory=list)
    formula: str | None = None
    molecularWeight: str | None = None
    brands: list[str] = Field(default_factory=list)
    updatedAt: str
    # The letter of the index /cas/ the page is listed under («0» — digits and other scripts).
    letter: str = '0'


class CasSection(Out):
    path: str
    nameRu: str
    nameEn: str | None = None


class CasPageResponse(Out):
    # Set instead of the page when the substance has its own page: the storefront answers 301 to /substances/<slug>/.
    substance: str | None = None
    page: CasPageOut | None = None
    # Top-level catalog sections of the offers, most offers first.
    sections: list[CasSection] = Field(default_factory=list)
    items: list[ProductPreview] = Field(default_factory=list)
    # The names next to this one in the index /cas/.
    neighbours: list[CasRef] = Field(default_factory=list)


class CasLetter(Out):
    letter: str
    count: int
    pageCount: int


class CasIndexOut(Out):
    """The index /cas/: the letters with their page counts and the substances with the most offers."""
    letters: list[CasLetter]
    total: int
    popular: list[CasRef]


class CasLetterOut(Out):
    letter: str
    page: int
    pageCount: int
    total: int
    items: list[CasRef]


class CasSitemapEntry(Out):
    cas: str
    updatedAt: str


class CasSitemapPage(Out):
    items: list[CasSitemapEntry]
    total: int
    page: int
    pageCount: int


class SubstanceListItem(SubstanceOut):
    count: int


class SubstancePage(Out):
    moved: str | None = None
    substance: SubstanceOut | None = None
    items: list[ProductPreview] = Field(default_factory=list)


class BrandOut(Out):
    slug: str
    name: str
    logo: str | None = None
    country: str | None = None
    customPackaging: bool
    wave: int | None = None
    # BrandContent of the storefront, per language.
    content: dict[str, Any]
    count: int
    updatedAt: str


class CountedPath(Out):
    slug: str
    count: int


class FeaturedProduct(Out):
    id: str
    slug: str
    name: str
    catalogNumber: str


class BrandPage(Out):
    moved: str | None = None
    brand: BrandOut | None = None
    products: list[ProductPreview] = Field(default_factory=list)
    featuredProducts: list[FeaturedProduct] = Field(default_factory=list)
    categories: list[CountedPath] = Field(default_factory=list)
    # CAS pages of the brand's substances with the most offers.
    casPages: list[CasRef] = Field(default_factory=list)


class ProductsPage(Out):
    items: list[ProductPreview]
    total: int


class SitemapEntry(Out):
    slug: str
    updatedAt: str
    hasEn: bool


class SitemapPage(Out):
    items: list[SitemapEntry]
    total: int
    page: int
    pageCount: int


class FeedItem(Out):
    id: str
    slug: str
    name: str
    brand: str
    catalogNumber: str
    cas: str | None = None
    categorySlug: str
    image: str | None = None
    description: str | None = None
    packagings: list[str] = Field(default_factory=list)
    customPackaging: bool = False


class FeedOut(Out):
    items: list[FeedItem]
    categories: list[CategoryNode]


class CartIn(BaseModel):
    items: list[dict[str, Any]] = Field(max_length=200)


class CartOut(Out):
    items: list[dict[str, Any]]
    updatedAt: str | None = None


CategoryNode.model_rebuild()
