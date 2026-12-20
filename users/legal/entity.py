"""Public corporate details from Panama Public Registry, deed 7179, folio 155793807."""

CONFIO_LEGAL_ENTITY = {
    'name': 'CONFÍO GLOBAL, S.A.',
    'jurisdiction': 'República de Panamá',
    'folio': '155793807',
    'address': 'PH Neo Plaza, tercer piso, oficina 304, Calle Eusebio A. Morales, El Cangrejo, Panamá, República de Panamá',
    'email': 'support@confio.lat',
}

ENTITY_DESCRIPTION = (
    f"{CONFIO_LEGAL_ENTITY['name']}, sociedad constituida en la {CONFIO_LEGAL_ENTITY['jurisdiction']} "
    f"e inscrita en el Registro Público de Panamá bajo el folio mercantil {CONFIO_LEGAL_ENTITY['folio']}"
)
AGENT_ADDRESS = f"Dirección del agente residente: {CONFIO_LEGAL_ENTITY['address']}."
