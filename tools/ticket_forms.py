"""Problem-specific intake forms for existing private ticket channels."""
import discord

TICKET_FIELDS = {
    'deposit': [('Network and token', True), ('Amount', True), ('Transaction hash or receipt', False)],
    'withdraw': [('Network and token', True), ('Amount', True), ('Receipt or destination (public)', False)],
    'nft': [('NFT asset ID or collection', True), ('WAX account (public)', False)],
    'general': [('Subject', True)],
}


class TicketIntake(discord.ui.Modal):
    def __init__(self, cog, category, user_id):
        super().__init__(title=f'{category.title()} support', timeout=600)
        self.cog, self.category, self.user_id = cog, category, user_id
        self.fields = []
        for label, required in TICKET_FIELDS[category]:
            field = discord.ui.TextInput(label=label, required=required, max_length=200)
            self.fields.append(field)
            self.add_item(field)
        self.details = discord.ui.TextInput(label='What happened? (no passwords or keys)', style=discord.TextStyle.paragraph, max_length=1000)
        self.add_item(self.details)

    async def on_submit(self, interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message('Open your own ticket form.', ephemeral=True)
            return
        fields = {field.label: str(field.value).strip() for field in self.fields}
        fields['Description'] = str(self.details.value).strip()
        reason = '\n'.join(f'**{key}:** {value}' for key, value in fields.items() if value)
        await self.cog.create_ticket(interaction, reason, category=self.category, details=fields)


class TicketCategoryView(discord.ui.View):
    def __init__(self, cog, user_id):
        super().__init__(timeout=300)
        self.user_id = user_id
        picker = discord.ui.Select(placeholder='What do you need help with?', options=[
            discord.SelectOption(label=label, value=value) for label, value in [
                ('Deposit', 'deposit'), ('Withdrawal', 'withdraw'), ('NFT', 'nft'), ('General question', 'general')]])
        async def choose(interaction):
            await interaction.response.send_modal(TicketIntake(cog, picker.values[0], user_id))
        picker.callback = choose
        self.add_item(picker)

    async def interaction_check(self, interaction):
        if interaction.user.id == self.user_id:
            return True
        await interaction.response.send_message('Open your own ticket form.', ephemeral=True)
        return False
