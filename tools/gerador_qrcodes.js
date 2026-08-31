function lerControles() {
  return {
    prefixo: document.getElementById('ctrl-prefixo').value || 'jbx',
    inicio: parseInt(document.getElementById('ctrl-inicio').value) || 0,
    fim: parseInt(document.getElementById('ctrl-fim').value) || 0,
    digitos: parseInt(document.getElementById('ctrl-digitos').value) || 3,
    tamQr: parseFloat(document.getElementById('ctrl-tam-qr').value) || 37,
    espacoPar: parseFloat(document.getElementById('ctrl-espaco-par').value) || 8,
    margemEscrita: parseFloat(document.getElementById('ctrl-margem-escrita').value) || 12,
    margemExternaV: parseFloat(document.getElementById('ctrl-margem-externa-v').value) || 5,
    margemExternaH: parseFloat(document.getElementById('ctrl-margem-externa-h').value) || 15,
    espacoParesV: parseFloat(document.getElementById('ctrl-espaco-pares-v').value) || 2,
    espacoParesH: parseFloat(document.getElementById('ctrl-espaco-pares-h').value) || 12,
    espacoBorda: parseFloat(document.getElementById('ctrl-espaco-borda').value) || -4,
    paresPorLinha: parseInt(document.getElementById('ctrl-pares-linha').value) || 2,
    tamFonte: parseFloat(document.getElementById('ctrl-tam-fonte').value) || 3,
  };
}

function gerarCodigos(cfg) {
  const codigos = [];
  for (let i = cfg.inicio; i <= cfg.fim; i++) {
    codigos.push(`${cfg.prefixo}-${String(i).padStart(cfg.digitos, '0')}`);
  }
  return codigos;
}

function montarPares(codigos) {
  const pares = [];
  for (let i = 0; i < codigos.length; i += 2) {
    pares.push([codigos[i], codigos[i + 1] || null]);
  }
  return pares;
}

function gerarSvgQr(codigo) {
  const qr = qrcode(0, 'M');
  qr.addData(codigo);
  qr.make();
  const moduleCount = qr.getModuleCount();
  const cellSize = 10;
  let svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${moduleCount * cellSize} ${moduleCount * cellSize}" shape-rendering="crispEdges">`;
  svg += `<rect width="100%" height="100%" fill="#ffffff"/>`;
  for (let r = 0; r < moduleCount; r++) {
    for (let c = 0; c < moduleCount; c++) {
      if (qr.isDark(r, c)) {
        svg += `<rect x="${c * cellSize}" y="${r * cellSize}" width="${cellSize}" height="${cellSize}" fill="#000000"/>`;
      }
    }
  }
  svg += `</svg>`;
  return svg;
}

function criarMetade(codigo, cfg) {
  const metade = document.createElement('div');
  metade.className = 'metade';

  const margem = document.createElement('div');
  margem.className = 'margem-escrita';
  metade.appendChild(margem);

  const qrWrap = document.createElement('div');
  qrWrap.className = 'qr-canvas-wrap';
  metade.appendChild(qrWrap);

  if (codigo) {
    qrWrap.innerHTML = gerarSvgQr(codigo);

    const texto = document.createElement('div');
    texto.className = 'codigo-texto';
    texto.textContent = codigo;
    metade.appendChild(texto);
  }

  return metade;
}

function calcularLinhasPorPagina(cfg) {
  // margem-escrita + seu margin-bottom (2mm) + qr + texto (fonte * line-height ~1.4)
  const alturaLinhaMm = cfg.margemEscrita + 2 + cfg.tamQr + cfg.tamFonte * 1.4;
  const alturaUtilMm = 297 - 2 * cfg.margemExternaV;
  return Math.max(1, Math.floor((alturaUtilMm + cfg.espacoParesV) / (alturaLinhaMm + cfg.espacoParesV)));
}

function renderizar() {
  const cfg = lerControles();

  document.documentElement.style.setProperty('--tam-qr', cfg.tamQr + 'mm');
  document.documentElement.style.setProperty('--espaco-par', cfg.espacoPar + 'mm');
  document.documentElement.style.setProperty('--margem-escrita', cfg.margemEscrita + 'mm');
  document.documentElement.style.setProperty('--margem-externa-v', cfg.margemExternaV + 'mm');
  document.documentElement.style.setProperty('--margem-externa-h', cfg.margemExternaH + 'mm');
  document.documentElement.style.setProperty('--espaco-pares-v', cfg.espacoParesV + 'mm');
  document.documentElement.style.setProperty('--espaco-pares-h', cfg.espacoParesH + 'mm');
  document.documentElement.style.setProperty('--pares-por-linha', cfg.paresPorLinha);
  document.documentElement.style.setProperty('--tam-fonte', cfg.tamFonte + 'mm');
  document.documentElement.style.setProperty('--largura-par', ((cfg.tamQr * 2) + cfg.espacoPar) + 'mm');
  document.documentElement.style.setProperty('--espaco-borda', cfg.espacoBorda + 'mm');

  const codigos = gerarCodigos(cfg);
  const pares = montarPares(codigos);

  const linhasPorPagina = calcularLinhasPorPagina(cfg);
  const paresPorPagina = linhasPorPagina * cfg.paresPorLinha;

  const wrapper = document.getElementById('wrapper');
  wrapper.innerHTML = '';

  // Garante pelo menos uma folha vazia para visualização
  const totalPares = Math.max(pares.length, 1);
  for (let inicio = 0; inicio < totalPares; inicio += paresPorPagina) {
    const parcela = pares.slice(inicio, inicio + paresPorPagina);
    const folha = document.createElement('div');
    folha.className = 'folha';

    for (const [codigoA, codigoB] of parcela) {
      const par = document.createElement('div');
      par.className = 'par';
      par.appendChild(criarMetade(codigoA, cfg));
      par.appendChild(criarMetade(codigoB, cfg));
      folha.appendChild(par);
    }

    wrapper.appendChild(folha);
  }

  const larguraPar = (cfg.tamQr * 2) + cfg.espacoPar;
  const larguraUtil = 210 - (2 * cfg.margemExternaH);
  const cabemNaLargura = Math.floor((larguraUtil + cfg.espacoParesH) / (larguraPar + cfg.espacoParesH));
  const totalPaginas = Math.ceil(pares.length / paresPorPagina) || 1;

  const infoEl = document.getElementById('info-layout');
  const botaoAjuste = document.getElementById('btn-auto-ajustar');
  const larguraTotalEscolhida = (cfg.paresPorLinha * larguraPar) + ((cfg.paresPorLinha - 1) * cfg.espacoParesH);

  if (larguraTotalEscolhida > larguraUtil) {
    infoEl.innerHTML = `<strong style="color:#e25c5c">Excede a largura!</strong> ` +
      `${cfg.paresPorLinha} par(es) × ${larguraPar.toFixed(1)}mm = ${larguraTotalEscolhida.toFixed(1)}mm, ` +
      `util: ${larguraUtil.toFixed(0)}mm. Max: ${cabemNaLargura} par(es)/linha.`;
    botaoAjuste.style.display = 'inline-block';
  } else {
    infoEl.textContent =
      `${codigos.length} QR codes · ${pares.length} par(es) · ${totalPaginas} pág. ` +
      `(${linhasPorPagina} linha(s)/pág · ${cabemNaLargura} par(es)/linha disponíveis)`;
    botaoAjuste.style.display = 'none';
  }
}

function autoAjustarParesPorLinha() {
  const cfg = lerControles();
  const larguraPar = (cfg.tamQr * 2) + cfg.espacoPar;
  const larguraUtil = 210 - (2 * cfg.margemExternaH);
  const cabem = Math.max(1, Math.floor((larguraUtil + cfg.espacoParesH) / (larguraPar + cfg.espacoParesH)));
  document.getElementById('ctrl-pares-linha').value = cabem;
  renderizar();
}

document.querySelectorAll('.painel-controles input').forEach(input => {
  input.addEventListener('input', renderizar);
});

renderizar();
