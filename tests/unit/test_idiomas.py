import pytest

from core_api.services.rag.responder import PROMPTS_SISTEMA, montar_prompt_sistema
from core_api.utils.idiomas import IDIOMAS_PADRAO, ler_idiomas


@pytest.mark.parametrize(
    "valor, esperado",
    [
        ("pt-BR,en,es", ["pt-BR", "en", "es"]),
        (" pt-BR , en ,, es ", ["pt-BR", "en", "es"]),
        ("pt-BR,en,pt-BR", ["pt-BR", "en"]),
    ],
)
def test_lista_sem_espacos_vazios_nem_repetidos(valor, esperado):
    assert ler_idiomas(valor, "pt-BR")[0] == esperado


@pytest.mark.parametrize("valor", [None, "", " , "])
def test_sem_idioma_usa_os_idiomas_padrao(valor):
    assert ler_idiomas(valor, "pt-BR") == (list(IDIOMAS_PADRAO), "pt-BR")


def test_padrao_da_lista_e_mantido_sem_espacos():
    assert ler_idiomas("pt-BR,en", " en ")[1] == "en"


@pytest.mark.parametrize("padrao", ["pt-BR", "", None])
def test_padrao_fora_da_lista_vira_o_primeiro_idioma(padrao):
    assert ler_idiomas("en,es", padrao) == (["en", "es"], "en")


@pytest.mark.parametrize("idioma", ["pt-BR", "en"])
def test_idioma_com_prompt_proprio_usa_o_prompt_dele(idioma):
    assert montar_prompt_sistema(idioma) == PROMPTS_SISTEMA[idioma]


def test_sem_idioma_usa_o_prompt_em_portugues():
    assert montar_prompt_sistema(None) == PROMPTS_SISTEMA["pt-BR"]


def test_idioma_novo_pede_a_resposta_no_idioma_do_codigo():
    prompt = montar_prompt_sistema("es")

    assert "Answer always in the language whose code is es" in prompt
    assert "Answer always in English" not in prompt
