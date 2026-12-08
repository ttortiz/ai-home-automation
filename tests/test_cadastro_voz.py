"""Cadastro de voz conversando: o LLM só começa; o roteiro das frases é do orquestrador."""

from datetime import date

from app.agents.voz import CadastroVoz, VozDomain, slug
from app.contracts import InboundMessage, LLMResponse, ToolCall
from app.orchestrator import Orchestrator
from tests.test_orchestrator import CONFIG, FakeCasa, ScriptedLLM, db, text_turn  # noqa: F401

FRASES = ["Frase um.", "Frase dois.", ("Mais alto. ", "Frase três.")]


class FakeVoz:
    def __init__(self, falha: bool = False):
        self.falha = falha
        self.gravacoes: list[tuple[str, str, str]] = []

    async def adicionar_gravacao(self, pessoa, nome, clip):
        if self.falha:
            raise RuntimeError("voz fora do ar")
        self.gravacoes.append((pessoa, nome, clip))
        return len(self.gravacoes)

    async def pessoas(self):
        return [{"id": "thiago", "nome": "Thiago", "amostras": 8}]


def cadastrar_turn(nome="Maria"):
    return LLMResponse(
        content=[{"type": "tool_use", "id": "c1", "name": "voz__cadastrar_voz", "input": {"nome": nome}}],
        stop_reason="tool_use",
        text="",
        tool_calls=[ToolCall(id="c1", name="voz__cadastrar_voz", arguments={"nome": nome})],
        model="fake",
    )


async def _orq(db, llm, voz):
    await db.seed_users([{"name": "Casa (voz)", "identities": [{"channel": "ha", "external_id": "casa"}]}])
    cadastro = CadastroVoz(voz, frases=FRASES)
    orq = Orchestrator(db, llm, lambda: [FakeCasa(), VozDomain(cadastro)], CONFIG, max_rounds=4, today=lambda: date(2026, 12, 7), cadastro=cadastro)
    return orq


def ha(text, sid=None, clip=None):
    return InboundMessage(channel="ha", external_user_id="casa", text=text, session_id=sid, voz_clip=clip)


async def test_cadastro_completo_pede_cada_frase_e_salva(db):
    voz = FakeVoz()
    llm = ScriptedLLM([text_turn("Qual o nome da pessoa?"), cadastrar_turn("Maria José")])
    orq = await _orq(db, llm, voz)

    r = await orq.handle(ha("quero cadastrar uma nova pessoa"))
    assert r.text == "Qual o nome da pessoa?"
    r = await orq.handle(ha("Maria José", r.session_id, clip="c0"))
    assert r.text.startswith("Vamos cadastrar a voz de Maria José.") and "Frase 1 de 3. Repita: Frase um." in r.text
    assert r.continuar is True
    sid = r.session_id

    r = await orq.handle(ha("frase um", sid, clip="c1"))
    assert r.text == "Ótimo. Frase 2 de 3. Repita: Frase dois." and r.continuar
    r = await orq.handle(ha("frase dois", sid, clip="c2"))
    assert r.text == "Ótimo. Frase 3 de 3. Mais alto. Repita: Frase três."
    r = await orq.handle(ha("frase três", sid, clip="c3"))
    assert r.text.startswith("Pronto! Gravei 3 frases de Maria José.") and r.continuar is False
    assert voz.gravacoes == [("maria-jose", "Maria José", "c1"), ("maria-jose", "Maria José", "c2"), ("maria-jose", "Maria José", "c3")]
    assert len(llm.seen) == 2  # as frases não passaram pelo LLM

    # Depois do cadastro, a conversa volta ao normal e o histórico continua válido.
    llm.responses.append(text_turn("De nada!"))
    r = await orq.handle(ha("obrigado", sid))
    assert r.text == "De nada!"
    roles = [m["role"] for m in llm.seen[-1]["messages"]]
    assert all(a != b for a, b in zip(roles, roles[1:]))  # user e assistant alternados


async def test_sem_gravacao_repete_e_depois_pula(db):
    voz = FakeVoz()
    orq = await _orq(db, ScriptedLLM([cadastrar_turn()]), voz)
    sid = (await orq.handle(ha("cadastra a voz da Maria"))).session_id
    r = await orq.handle(ha("frase um", sid, clip=None))
    assert r.text == "Não consegui gravar essa. Vamos de novo. Frase 1 de 3. Repita: Frase um."
    r = await orq.handle(ha("frase um", sid, clip=None))
    assert r.text.startswith("Essa não deu, vamos para a próxima. Frase 2 de 3")


async def test_servico_fora_do_ar_termina_avisando(db):
    orq = await _orq(db, ScriptedLLM([cadastrar_turn()]), FakeVoz(falha=True))
    sid = (await orq.handle(ha("cadastra a voz da Maria"))).session_id
    r = None
    for i in range(6):
        r = await orq.handle(ha("frase", sid, clip=f"c{i}"))
    assert "Só consegui gravar 0 frases" in r.text and r.continuar is False


async def test_cancelar_no_meio(db):
    voz = FakeVoz()
    llm = ScriptedLLM([cadastrar_turn()])
    orq = await _orq(db, llm, voz)
    sid = (await orq.handle(ha("cadastra a voz da Maria"))).session_id
    await orq.handle(ha("frase um", sid, clip="c1"))
    r = await orq.handle(ha("cancelar", sid, clip="c2"))
    assert r.text == "Cadastro de voz cancelado." and r.continuar is False
    assert len(voz.gravacoes) == 1


async def test_cadastro_por_texto_nao_comeca(db):
    llm = ScriptedLLM([cadastrar_turn(), text_turn("Só dá para cadastrar falando com o alto-falante.")])
    orq = await _orq(db, llm, FakeVoz())
    r = await orq.handle(InboundMessage(channel="web", external_user_id="thiago", text="cadastra a voz da Maria"))
    assert r.text == "Só dá para cadastrar falando com o alto-falante."
    assert not orq.cadastro.ativo(r.session_id)


def test_slug():
    assert slug("Maria José") == "maria-jose"
    assert slug("  Léo  ") == "leo"


async def test_voz_nao_reconhecida_vai_marcada(db):
    llm = ScriptedLLM([text_turn("Não reconheci sua voz.")])
    orq = await _orq(db, llm, FakeVoz())
    await orq.handle(InboundMessage(channel="ha", external_user_id="casa", text="quem sou eu?", falante=""))
    assert llm.seen[0]["messages"][-1]["content"][0]["text"] == "[Falando: voz não reconhecida] quem sou eu?"


async def test_corrigir_nome():
    class V(FakeVoz):
        renomeados = []

        async def pessoas(self):
            return [{"id": "tiago", "nome": "Tiago", "amostras": 10}]

        async def renomear(self, pessoa, nome):
            self.renomeados.append((pessoa, nome))

    v = V()
    dom = VozDomain(CadastroVoz(v))
    r = await dom.call("voz__corrigir_nome", {"nome_atual": "Tiago", "nome_correto": "Thiago"}, None)
    assert not r.is_error and v.renomeados == [("tiago", "Thiago")]
    r = await dom.call("voz__corrigir_nome", {"nome_atual": "Maria", "nome_correto": "Mari"}, None)
    assert r.is_error and "Cadastrados: Tiago" in r.text
