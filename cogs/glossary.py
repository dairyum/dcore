"""Bilingual crypto glossary for the DTEMPEST community."""
import re
import unicodedata

import discord
from discord import app_commands
from discord.ext import commands


GLOSSARY = {
    "gas": {
        "aliases": ("gas fee", "network fee", "tarifa de gas"),
        "es": "La comisión que cobra una red blockchain por procesar una transacción.",
        "en": "The network fee paid to process a transaction on a blockchain.",
        "dcore": "En retiros por redes EVM como Base, Polygon o BNB Chain, el gas es independiente del saldo que envías.",
    },
    "slippage": {
        "aliases": ("deslizamiento", "price impact"),
        "es": "La diferencia permitida entre el precio esperado y el precio final de un swap.",
        "en": "The allowed difference between the expected swap price and the final execution price.",
        "dcore": "Un slippage alto puede hacer que recibas menos tokens; revisa siempre la cotización antes de confirmar un swap.",
    },
    "memo": {
        "aliases": ("tag", "destination tag", "destination memo", "memo id", "etiqueta", "dest tag"),
        "es": "Un identificador adicional que algunos exchanges y redes usan para asignar un depósito a la cuenta correcta.",
        "en": "An extra identifier used by some exchanges and networks to assign a deposit to the correct account.",
        "dcore": "Si el depósito o retiro indica memo/tag, cópialo exactamente. Una dirección correcta sin memo puede no acreditarse automáticamente.",
    },
    "seed phrase": {
        "aliases": ("seed", "recovery phrase", "frase semilla", "frase de recuperacion", "mnemonic"),
        "es": "La lista de palabras que recupera una wallet autocustodiada. Equivale al control total de los fondos.",
        "en": "The list of words that restores a self-custody wallet. It gives complete control of its funds.",
        "dcore": "DTEMPEST nunca necesita tu seed phrase. No la envíes por DM, ticket, formulario ni web.",
        "warning": "Never share it with anyone.",
    },
    "private key": {
        "aliases": ("privatekey", "clave privada", "secret key"),
        "es": "Una credencial secreta que autoriza movimientos desde una wallet.",
        "en": "A secret credential that authorizes transactions from a wallet.",
        "dcore": "Ningún administrador ni bot legítimo debe pedirla. Quien la tenga puede mover los fondos.",
        "warning": "Never share it with anyone.",
    },
    "staking": {
        "aliases": ("stake", "apostar", "bloqueo de tokens"),
        "es": "Bloquear activos en un protocolo para contribuir a su funcionamiento o recibir recompensas, según sus reglas.",
        "en": "Locking assets in a protocol to help operate it or earn protocol-defined rewards.",
        "dcore": "No confundas staking con el sistema de minería o niveles de DCORE: cada mecanismo tiene reglas y riesgos distintos.",
    },
    "wallet": {
        "aliases": ("billetera", "cartera"),
        "es": "Herramienta o cuenta que permite recibir, ver y, según el tipo, autorizar movimientos de criptoactivos.",
        "en": "A tool or account used to receive, view and, depending on the type, authorize crypto transactions.",
        "dcore": "Tu saldo interno de DTEMPEST es distinto de una wallet autocustodiada externa; comprueba siempre dónde están los fondos.",
    },
    "address": {
        "aliases": ("wallet address", "direccion", "dirección", "deposit address"),
        "es": "Identificador público al que se envían activos en una red específica.",
        "en": "A public identifier that receives assets on a specific network.",
        "dcore": "Una dirección puede ser válida pero pertenecer a otra red o token. Verifica red, activo y memo antes de enviar.",
    },
    "network": {
        "aliases": ("chain", "blockchain", "red", "cadena"),
        "es": "La blockchain concreta que procesa y registra una transacción.",
        "en": "The specific blockchain that processes and records a transaction.",
        "dcore": "El mismo token puede existir en varias redes. Selecciona la misma red tanto al retirar como al depositar.",
    },
    "transaction hash": {
        "aliases": ("tx hash", "txid", "hash", "transaction id", "id de transaccion", "id de transacción"),
        "es": "Identificador único de una transacción registrado en la blockchain o en el sistema.",
        "en": "A unique identifier for a transaction recorded on a blockchain or system.",
        "dcore": "Úsalo para consultar el estado de un movimiento; no revela claves privadas ni permite modificar la transacción.",
    },
    "confirmation": {
        "aliases": ("confirmations", "confirmacion", "confirmación"),
        "es": "Bloques o validaciones posteriores que aumentan la certeza de que una transacción no será revertida.",
        "en": "Later blocks or validations that increase confidence a transaction will not be reverted.",
        "dcore": "Un depósito puede aparecer primero como pendiente. Espera las confirmaciones requeridas por la red antes de asumir que está disponible.",
    },
    "swap": {
        "aliases": ("exchange", "intercambio", "cambio"),
        "es": "Intercambio de un token por otro, normalmente a través de un pool de liquidez o un exchange.",
        "en": "Exchanging one token for another, usually through a liquidity pool or exchange.",
        "dcore": "Revisa el token que entregas, el que recibes, la tasa, la comisión y el slippage antes de ejecutar.",
    },
    "liquidity": {
        "aliases": ("liquidez", "liquidity pool", "pool de liquidez"),
        "es": "La facilidad con la que un activo puede comprarse o venderse sin alterar demasiado su precio.",
        "en": "How easily an asset can be bought or sold without moving its price too much.",
        "dcore": "Poca liquidez suele significar mayor slippage y más riesgo al hacer swaps de importes grandes.",
    },
    "nft": {
        "aliases": ("non fungible token", "token no fungible"),
        "es": "Activo digital único o distinguible cuyo registro de propiedad se gestiona en una blockchain.",
        "en": "A unique or distinguishable digital asset whose ownership record is managed on a blockchain.",
        "dcore": "Antes de depositar un NFT, confirma colección, red y memo. Un NFT no siempre tiene liquidez ni precio garantizado.",
    },
    "bridge": {
        "aliases": ("puente", "cross chain", "cross-chain"),
        "es": "Servicio que mueve o representa activos entre blockchains diferentes.",
        "en": "A service that moves or represents assets between different blockchains.",
        "dcore": "Los bridges añaden riesgo operativo y de smart contract. Verifica siempre dominio, red de origen y red de destino.",
    },
    "dex": {
        "aliases": ("decentralized exchange", "exchange descentralizado", "intercambio descentralizado"),
        "es": "Exchange que permite swaps mediante contratos o pools en lugar de un intermediario tradicional.",
        "en": "An exchange that enables swaps through contracts or pools instead of a traditional intermediary.",
        "dcore": "La ejecución depende de liquidez, gas y slippage; valida el token y el contrato cuando uses un DEX externo.",
    },
    "cex": {
        "aliases": ("centralized exchange", "exchange centralizado", "intercambio centralizado"),
        "es": "Plataforma centralizada que custodia cuentas y facilita compraventa de activos.",
        "en": "A centralized platform that holds accounts and facilitates asset trading.",
        "dcore": "Al enviar a un CEX, sigue exactamente su red y memo/tag. Las reglas de acreditación las establece el exchange.",
    },
    "token contract": {
        "aliases": ("contract address", "contract", "contrato", "direccion de contrato", "dirección de contrato"),
        "es": "Dirección del contrato inteligente que identifica un token en una red compatible.",
        "en": "The smart-contract address that identifies a token on a compatible network.",
        "dcore": "El símbolo no basta para identificar un token. Contrasta la dirección del contrato con una fuente oficial antes de usarlo.",
    },
    "hot wallet": {
        "aliases": ("hotwallet", "wallet caliente", "billetera caliente"),
        "es": "Wallet conectada a internet y usada para operaciones frecuentes.",
        "en": "A wallet connected to the internet and used for frequent operations.",
        "dcore": "Las hot wallets facilitan retiros, pero requieren controles operativos y límites de exposición más estrictos.",
    },
}


def normalize_term(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.strip().lower())
    without_accents = "".join(char for char in decomposed if not unicodedata.combining(char))
    return re.sub(r"\s+", " ", without_accents)


TERM_INDEX = {
    normalize_term(alias): key
    for key, entry in GLOSSARY.items()
    for alias in (key, *entry["aliases"])
}


class Glossary(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(name="glossary", description="Explain a crypto term in English and Spanish")
    @app_commands.describe(termino="Example: gas, slippage, memo, seed phrase or staking")
    async def glossary(self, ctx: commands.Context, *, termino: str):
        key = TERM_INDEX.get(normalize_term(termino))
        if not key:
            available = ", ".join(f"`{term}`" for term in sorted(GLOSSARY))
            await ctx.send(
                f"❓ I don't have **{discord.utils.escape_markdown(termino[:80])}** yet. Try: {available}",
                ephemeral=True,
            )
            return

        entry = GLOSSARY[key]
        embed = discord.Embed(title=f"📚 {key.upper()}", color=discord.Color.blurple())
        embed.add_field(name="🇬🇧 English", value=entry["en"], inline=False)
        embed.add_field(name="🇪🇸 Español", value=entry["es"], inline=False)
        embed.add_field(name="DTEMPEST context", value=entry["dcore"], inline=False)
        if entry.get("warning"):
            embed.add_field(name="⚠️ Security", value=entry["warning"], inline=False)
        embed.set_footer(text="Use /glossary <term> • Terms work in English or Spanish")
        await ctx.send(embed=embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(Glossary(bot))
