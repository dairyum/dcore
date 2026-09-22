from __future__ import annotations
import eospy.cleos
import eospy.keys
import pytz
import datetime as dt
from typing import Any, Tuple


class Action:
    def __init__(self, contract: atomicassets, action: str, args: dict):
        self.contract = contract
        self.action = action
        self.args = args
        self.result = self()

    def __str__(self):
        return f"atomicassets::{self.action}({self.args})"

    def __repr__(self):
        return str(self)

    def __call__(self):
        return self.contract.call(self.action, self.args)


class atomicassets:
    def __init__(self, actor: str = "", permission: str = "active", node: str = "https://wax.greymass.com"):
        self.wax = eospy.cleos.Cleos(url=node, version='v1')
        self.actor = actor
        self.permission = permission

    def __str__(self):
        return f"atomicassets(actor={self.actor}, permission={self.permission}, node={self.wax.url})"

    def set_actor(self, actor: str):
        self.actor = actor

    def generatePayload(self, account: str, name: str) -> dict:
        if self.actor == "":
            raise ValueError("actor is not set")
        return {
            "account": account, "name": name,
            "authorization": [{"actor": self.actor, "permission": self.permission}],
        }

    def return_payload(self, payload, args) -> dict:
        if not args:
            payload['data'] = ''
            return payload
        data = self.wax.abi_json_to_bin(payload['account'], payload['name'], args)
        payload['data'] = data['binargs']
        return payload

    def call(self, action: str, args: dict) -> dict:
        return self.return_payload(self.generatePayload("atomicassets", action), args)

    def _action(self, on_chain: str, **kwargs) -> Action:
        return Action(self, on_chain, kwargs)

    def acceptoffer(self, offer_id: int) -> Action:
        return self._action("acceptoffer", offer_id=offer_id)

    def addcolauth(self, collection_name: str, account_to_add: str) -> Action:
        return self._action("addcolauth", collection_name=collection_name, account_to_add=account_to_add)

    def addconftoken(self, token_contract: str, token_symbol: str) -> Action:
        return self._action("addconftoken", token_contract=token_contract, token_symbol=token_symbol)

    def addnotifyacc(self, collection_name: str, account_to_add: str) -> Action:
        return self._action("addnotifyacc", collection_name=collection_name, account_to_add=account_to_add)

    def admincoledit(self, collection_format_extension: list) -> Action:
        return self._action("admincoledit", collection_format_extension=collection_format_extension)

    def announcedepo(self, owner: str, symbol_to_announce: str) -> Action:
        return self._action("announcedepo", owner=owner, symbol_to_announce=symbol_to_announce)

    def assets_s(self, asset_id: int, collection_name: str, schema_name: str, template_id: int, ram_payer: str, backed_tokens: list, immutable_serialized_data: list, mutable_serialized_data: list) -> Action:
        return self._action("assets_s", asset_id=asset_id, collection_name=collection_name, schema_name=schema_name, template_id=template_id, ram_payer=ram_payer, backed_tokens=backed_tokens, immutable_serialized_data=immutable_serialized_data, mutable_serialized_data=mutable_serialized_data)

    def backasset(self, payer: str, asset_owner: str, asset_id: int, token_to_back: str) -> Action:
        return self._action("backasset", payer=payer, asset_owner=asset_owner, asset_id=asset_id, token_to_back=token_to_back)

    def balances_s(self, owner: str, quantities: list) -> Action:
        return self._action("balances_s", owner=owner, quantities=quantities)

    def burnasset(self, asset_owner: str, asset_id: int) -> Action:
        return self._action("burnasset", asset_owner=asset_owner, asset_id=asset_id)

    def canceloffer(self, offer_id: int) -> Action:
        return self._action("canceloffer", offer_id=offer_id)

    def collections_s(self, collection_name: str, author: str, allow_notify: bool, authorized_accounts: list, notify_accounts: list, market_fee: float, serialized_data: list) -> Action:
        return self._action("collections_s", collection_name=collection_name, author=author, allow_notify=allow_notify, authorized_accounts=authorized_accounts, notify_accounts=notify_accounts, market_fee=market_fee, serialized_data=serialized_data)

    def config_s(self, asset_counter: int, template_counter: int, offer_counter: int, collection_format: list, supported_tokens: list) -> Action:
        return self._action("config_s", asset_counter=asset_counter, template_counter=template_counter, offer_counter=offer_counter, collection_format=collection_format, supported_tokens=supported_tokens)

    def createcol(self, author: str, collection_name: str, allow_notify: bool, authorized_accounts: list, notify_accounts: list, market_fee: float, data: str) -> Action:
        return self._action("createcol", author=author, collection_name=collection_name, allow_notify=allow_notify, authorized_accounts=authorized_accounts, notify_accounts=notify_accounts, market_fee=market_fee, data=data)

    def createoffer(self, sender: str, recipient: str, sender_asset_ids: list, recipient_asset_ids: list, memo: str) -> Action:
        return self._action("createoffer", sender=sender, recipient=recipient, sender_asset_ids=sender_asset_ids, recipient_asset_ids=recipient_asset_ids, memo=memo)

    def createschema(self, authorized_creator: str, collection_name: str, schema_name: str, schema_format: list) -> Action:
        return self._action("createschema", authorized_creator=authorized_creator, collection_name=collection_name, schema_name=schema_name, schema_format=schema_format)

    def createtempl(self, authorized_creator: str, collection_name: str, schema_name: str, transferable: bool, burnable: bool, max_supply: int, immutable_data: str) -> Action:
        return self._action("createtempl", authorized_creator=authorized_creator, collection_name=collection_name, schema_name=schema_name, transferable=transferable, burnable=burnable, max_supply=max_supply, immutable_data=immutable_data)

    def declineoffer(self, offer_id: int) -> Action:
        return self._action("declineoffer", offer_id=offer_id)

    def extended_symbol(self, sym: str, contract: str) -> Action:
        return self._action("extended_symbol", sym=sym, contract=contract)

    def extendschema(self, authorized_editor: str, collection_name: str, schema_name: str, schema_format_extension: list) -> Action:
        return self._action("extendschema", authorized_editor=authorized_editor, collection_name=collection_name, schema_name=schema_name, schema_format_extension=schema_format_extension)

    def forbidnotify(self, collection_name: str) -> Action:
        return self._action("forbidnotify", collection_name=collection_name)

    def init(self) -> Action:
        return self._action("init")

    def locktemplate(self, authorized_editor: str, collection_name: str, template_id: int) -> Action:
        return self._action("locktemplate", authorized_editor=authorized_editor, collection_name=collection_name, template_id=template_id)

    def logbackasset(self, asset_owner: str, asset_id: int, backed_token: str) -> Action:
        return self._action("logbackasset", asset_owner=asset_owner, asset_id=asset_id, backed_token=backed_token)

    def logburnasset(self, asset_owner: str, asset_id: int, collection_name: str, schema_name: str, template_id: int, backed_tokens: list, old_immutable_data: str, old_mutable_data: str, asset_ram_payer: str) -> Action:
        return self._action("logburnasset", asset_owner=asset_owner, asset_id=asset_id, collection_name=collection_name, schema_name=schema_name, template_id=template_id, backed_tokens=backed_tokens, old_immutable_data=old_immutable_data, old_mutable_data=old_mutable_data, asset_ram_payer=asset_ram_payer)

    def logmint(self, asset_id: int, authorized_minter: str, collection_name: str, schema_name: str, template_id: int, new_asset_owner: str, immutable_data: str, mutable_data: str, backed_tokens: list, immutable_template_data: str) -> Action:
        return self._action("logmint", asset_id=asset_id, authorized_minter=authorized_minter, collection_name=collection_name, schema_name=schema_name, template_id=template_id, new_asset_owner=new_asset_owner, immutable_data=immutable_data, mutable_data=mutable_data, backed_tokens=backed_tokens, immutable_template_data=immutable_template_data)

    def lognewoffer(self, offer_id: int, sender: str, recipient: str, sender_asset_ids: list, recipient_asset_ids: list, memo: str) -> Action:
        return self._action("lognewoffer", offer_id=offer_id, sender=sender, recipient=recipient, sender_asset_ids=sender_asset_ids, recipient_asset_ids=recipient_asset_ids, memo=memo)

    def lognewtempl(self, template_id: int, authorized_creator: str, collection_name: str, schema_name: str, transferable: bool, burnable: bool, max_supply: int, immutable_data: str) -> Action:
        return self._action("lognewtempl", template_id=template_id, authorized_creator=authorized_creator, collection_name=collection_name, schema_name=schema_name, transferable=transferable, burnable=burnable, max_supply=max_supply, immutable_data=immutable_data)

    def logsetdata(self, asset_owner: str, asset_id: int, old_data: str, new_data: str) -> Action:
        return self._action("logsetdata", asset_owner=asset_owner, asset_id=asset_id, old_data=old_data, new_data=new_data)

    def logtransfer(self, collection_name: str, _from: str, to: str, asset_ids: list, memo: str) -> Action:
        return Action(self, "logtransfer", {"collection_name": collection_name, "from": _from, "to": to, "asset_ids": asset_ids, "memo": memo})

    def mintasset(self, authorized_minter: str, collection_name: str, schema_name: str, template_id: int, new_asset_owner: str, immutable_data: str, mutable_data: str, tokens_to_back: list) -> Action:
        return self._action("mintasset", authorized_minter=authorized_minter, collection_name=collection_name, schema_name=schema_name, template_id=template_id, new_asset_owner=new_asset_owner, immutable_data=immutable_data, mutable_data=mutable_data, tokens_to_back=tokens_to_back)

    def offers_s(self, offer_id: int, sender: str, recipient: str, sender_asset_ids: list, recipient_asset_ids: list, memo: str, ram_payer: str) -> Action:
        return self._action("offers_s", offer_id=offer_id, sender=sender, recipient=recipient, sender_asset_ids=sender_asset_ids, recipient_asset_ids=recipient_asset_ids, memo=memo, ram_payer=ram_payer)

    def pair_string_ATOMIC_ATTRIBUTE(self, key: str, value: str) -> Action:
        return self._action("pair_string_ATOMIC_ATTRIBUTE", key=key, value=value)

    def payofferram(self, payer: str, offer_id: int) -> Action:
        return self._action("payofferram", payer=payer, offer_id=offer_id)

    def remcolauth(self, collection_name: str, account_to_remove: str) -> Action:
        return self._action("remcolauth", collection_name=collection_name, account_to_remove=account_to_remove)

    def remnotifyacc(self, collection_name: str, account_to_remove: str) -> Action:
        return self._action("remnotifyacc", collection_name=collection_name, account_to_remove=account_to_remove)

    def schemas_s(self, schema_name: str, format: list) -> Action:
        return self._action("schemas_s", schema_name=schema_name, format=format)

    def setassetdata(self, authorized_editor: str, asset_owner: str, asset_id: int, new_mutable_data: str) -> Action:
        return self._action("setassetdata", authorized_editor=authorized_editor, asset_owner=asset_owner, asset_id=asset_id, new_mutable_data=new_mutable_data)

    def setcoldata(self, collection_name: str, data: str) -> Action:
        return self._action("setcoldata", collection_name=collection_name, data=data)

    def setmarketfee(self, collection_name: str, market_fee: float) -> Action:
        return self._action("setmarketfee", collection_name=collection_name, market_fee=market_fee)

    def setversion(self, new_version: str) -> Action:
        return self._action("setversion", new_version=new_version)

    def templates_s(self, template_id: int, schema_name: str, transferable: bool, burnable: bool, max_supply: int, issued_supply: int, immutable_serialized_data: list) -> Action:
        return self._action("templates_s", template_id=template_id, schema_name=schema_name, transferable=transferable, burnable=burnable, max_supply=max_supply, issued_supply=issued_supply, immutable_serialized_data=immutable_serialized_data)

    def tokenconfigs_s(self, standard: str, version: str) -> Action:
        return self._action("tokenconfigs_s", standard=standard, version=version)

    def transfer(self, _from: str, to: str, asset_ids: list, memo: str) -> Action:
        return Action(self, "transfer", {"from": _from, "to": to, "asset_ids": asset_ids, "memo": memo})

    def withdraw(self, owner: str, token_to_withdraw: str) -> Action:
        return self._action("withdraw", owner=owner, token_to_withdraw=token_to_withdraw)

    def push_actions(self, private_keys: Any, *actions) -> Tuple[dict, bool]:
        trx = {
            "actions": [a.result for a in list(actions)]
        }
        trx['expiration'] = str(
            (dt.datetime.utcnow() + dt.timedelta(seconds=60)).replace(tzinfo=pytz.UTC))

        if isinstance(private_keys, str):
            private_keys = eospy.keys.EOSKey(private_keys)
        elif isinstance(private_keys, list):
            private_keys = [eospy.keys.EOSKey(i) for i in private_keys]

        resp = self.wax.push_transaction(trx, private_keys, broadcast=True)
        return resp, True

    def create_trx(self, private_key: str, **actions) -> Tuple[dict, dict]:
        ac = []
        for action_name, action_args in actions.items():
            method = getattr(self, action_name, None)
            if method is None or not callable(method):
                raise ValueError(f"Unknown action: {action_name}")
            if isinstance(action_args, dict):
                ac.append(method(**action_args))
            elif isinstance(action_args, (list, tuple)):
                ac.append(method(*action_args))
            else:
                ac.append(method(action_args))
        return self.push_actions(private_key, ac)


