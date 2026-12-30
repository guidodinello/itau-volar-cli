"""Mercado Libre pages as `get_page_text` saves them, trimmed to the lines the parser reads.

The layouts are copied from real saved pages (2026-11-28): prices split over lines ('$',
'6.672', ',', '20'), sellers with a trailing space, ratings with a leading space.
"""

SEARCH_PAGE = "\n".join(
    [
        "Mercado Libre Uruguay - Donde comprar y vender de todo",
        "Electrónica, Audio y VideoAudioAuriculares",
        "Beats fit pro",
        "33 resultados",
        "Filtros",
        "Precio",
        "$ 10.000 a $ 15.000",
        "Resultados",
        "Ordenar por",
        "Más relevantes",
        # A discounted card from an official store: crossed-out price, then the current one.
        "Disponible en 3 colores",
        "Auriculares Inalámbricos Beats Fit Pro Cancelación Activa De",
        "GLIC ",
        "$",
        "10.643",
        "$",
        "6.672",
        "37% OFF",
        "10 cuotas de ",
        "$",
        "667",
        ",",
        "20",
        " sin interés",
        "Envío gratis",
        # A dollar card with cents and a seller rating.
        "Ad",
        " ¡ÚLTIMA!",
        "Router Tp-link Archer Be400 Wifi 7 Tri-band 7.2gbps",
        "Tienda Ejemplo ",
        " 4.7",
        "US$",
        "249",
        "US$",
        "236",
        ",",
        "55",
        "5% OFF",
        "10 cuotas de ",
        "$",
        "991",
        ",",
        "14",
        " sin interés",
        # A card without a seller line.
        "Auriculares Beats By Dr. Dre Beats Fit Pro con cancelación de ruido, color violeta",
        "$",
        "14.900",
        "10 cuotas de ",
        "$",
        "1.490",
        " sin interés",
        # An ad card whose seller line has no trailing space, only its capitals.
        "Ad",
        "Kit Extensiones De Pestañas Negras Con Pinza Y Pegamento Box",
        "TIENDA MVD",
        "$",
        "890",
        "10 cuotas de ",
        "$",
        "89",
        " sin interés",
        # The first card again, as search pages repeat ads among the organic results.
        "Auriculares Inalámbricos Beats Fit Pro Cancelación Activa De",
        "GLIC ",
        "$",
        "10.643",
        "$",
        "6.672",
        "37% OFF",
        "10 cuotas de ",
        "$",
        "667",
        ",",
        "20",
        " sin interés",
        "Otras personas buscaron",
        "jbl endurance peak 3",
    ]
)

OFFICIAL_STORE_LISTING = "\n".join(
    [
        "Electrónica, Audio y Video",
        "Auriculares",
        "Vender uno igual",
        "Compartir",
        "",
        "Nuevo  |  1 vendido",
        "Auriculares Inalámbricos Beats Powerbeats Pro 2 Cancelación",
        "Agregar a favoritos",
        "OFERTA IMPERDIBLE",
        "$",
        "14.833",
        "$",
        "9.344",
        "37% OFF",
        "",
        "10 cuotas de ",
        "$",
        "934",
        ",",
        "40",
        " sin interés",
        "Cantidad:",
        "1 unidad",
        "Comprar ahora",
        "Agregar al carrito",
        "Tienda oficial",
        "GLIC",
        "",
        "+10 mil ventas",
        "Preguntas y respuestas",
        "Publicación #1519754514",
        "",
        "Denunciar",
    ]
)

USED_LISTING = "\n".join(
    [
        "Smartwatches",
        "Vender uno igual",
        "Compartir",
        "Usado",
        "Reloj Inteligente Garmin Forerunner 165 Negro Caja Original (Usado)",
        "Agregar a favoritos",
        "$",
        "7.500",
        "",
        "10 cuotas de ",
        "$",
        "750",
        " sin interés",
        "Comprar ahora",
        "Vendido por",
        "VENDEDOR123",
        "",
        "1 venta",
        "Publicación #1545682996",
        "",
        "Denunciar",
    ]
)

# What `take_snapshot` saves next to the page texts; not a page text, so never imported.
SNAPSHOT = "\n".join(
    [
        'uid=e1 RootWebArea "Garmin Forerunner 165 | MercadoLibre"',
        '  uid=e2 h1 "Garmin forerunner 165"',
    ]
)


def results_page(query: str, *cards: tuple[str, str]) -> str:
    """A search page holding just the given (title, price) cards."""
    lines = [query, "33 resultados", "Ordenar por", "Más relevantes"]
    for title, price in cards:
        lines += [title, "$", price]
    return "\n".join(lines)
