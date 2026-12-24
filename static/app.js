const destinoInterno = document.querySelector('select[name="destino"]')
if (destinoInterno) {
  function actualizarCopias() {
    for (const copia of document.querySelectorAll('input[name="copias"]')) {
      copia.disabled = copia.value === destinoInterno.value
      copia.parentElement.hidden = copia.disabled
      if (copia.disabled) copia.checked = false
    }
  }
  destinoInterno.addEventListener('change', actualizarCopias)
  actualizarCopias()
}

const dialogo = document.querySelector('dialog')
if (dialogo) {
  document.querySelector('#nuevo').addEventListener('click', () => dialogo.showModal())
  document.querySelector('#cancelar').addEventListener('click', () => dialogo.close())
  if (dialogo.hasAttribute('data-abrir')) dialogo.showModal()
}

for (const fila of document.querySelectorAll('tbody tr')) {
  fila.addEventListener('click', evento => {
    if (!evento.target.closest('a') && !window.getSelection().toString()) {
      fila.querySelector('a').click()
    }
  })
}

const movimiento = document.querySelector('#movimiento')
if (movimiento) {
  const accion = movimiento.elements.accion
  function actualizarAccion() {
    const cerrar = accion.value === 'cerrar'
    document.querySelector('#destino').hidden = cerrar
    movimiento.elements.area.disabled = cerrar
    document.querySelector('#nota').textContent = cerrar ? 'Respuesta final' : 'Nota de derivación'
    document.querySelector('#aviso').hidden = !cerrar
    movimiento.querySelector('button').textContent = cerrar ? 'Marcar atendido' : 'Derivar expediente'
  }
  accion.addEventListener('change', actualizarAccion)
  window.addEventListener('pageshow', actualizarAccion)
  actualizarAccion()
  movimiento.addEventListener('submit', evento => {
    if (accion.value === 'cerrar' && !window.confirm('¿Cerrar definitivamente este expediente?')) {
      evento.preventDefault()
    }
  })
}

for (const formulario of document.querySelectorAll('[data-confirmar]')) {
  formulario.addEventListener('submit', evento => {
    if (!window.confirm(formulario.dataset.confirmar)) evento.preventDefault()
  })
}
