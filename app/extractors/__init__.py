_ANIMEGO_DOMAINS = ('animego.', 'aniboom.', 'kodik.info', 'kodik.biz', 'kodik.cc', 'kodikplayer.')


def find_extractor_for_url(url: str):
    """
    Возвращает экземпляр подходящего экстрактора для URL или None.
    Экстракторы (и их зависимости bs4/requests) импортируются лениво только при совпадении URL.
    """
    if not url:
        return None
    u = url.lower()
    if any(d in u for d in _ANIMEGO_DOMAINS):
        from .animego import AnimeGoExtractor
        if AnimeGoExtractor.can_handle(url):
            return AnimeGoExtractor()
    if 'pinterest.' in u or 'pin.it' in u:
        from .pinterest import PinterestExtractor
        if PinterestExtractor.can_handle(url):
            return PinterestExtractor()
    return None
