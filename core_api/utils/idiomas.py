"""
Idiomas aceitos nas perguntas, lidos da configuração (AKA-68, decisão D14).

Incluir um idioma é só mudar o .env, sem mexer no código:
    IDIOMAS_ACEITOS=pt-BR,en,es
    IDIOMA_PADRAO=pt-BR
"""

IDIOMAS_PADRAO = ("pt-BR", "en")


def ler_idiomas(valor, padrao=None):
    """Transforma "pt-BR, en,es" na lista de idiomas e escolhe o padrão.

    Espaços, itens vazios e repetidos são ignorados. Sem nenhum idioma, vale
    IDIOMAS_PADRAO. O padrão precisa estar na lista; se não estiver, é o
    primeiro idioma da lista.
    """
    idiomas = []
    for item in (valor or "").split(","):
        codigo = item.strip()
        if codigo and codigo not in idiomas:
            idiomas.append(codigo)
    if not idiomas:
        idiomas = list(IDIOMAS_PADRAO)

    padrao = (padrao or "").strip()
    if padrao not in idiomas:
        padrao = idiomas[0]
    return idiomas, padrao
