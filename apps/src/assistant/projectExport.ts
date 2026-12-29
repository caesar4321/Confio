import {Platform} from 'react-native';
import Share from 'react-native-share';

export const mime = {
  xlsx: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  csv: 'text/csv',
  pdf: 'application/pdf',
};
function today() {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000)
    .toISOString()
    .slice(0, 10);
}

export async function shareProject(
  format: keyof typeof mime | 'zip',
  file: string,
  kind?: string,
) {
  if (!file) throw new Error('FIO_NO_FILE');
  // RNShare adds the extension on Android. iOS uses the literal filename.
  const name =
    'Fio-' +
    (kind === 'ledger' || kind === 'trip' ? kind : 'project') +
    '-' +
    today() +
    '-' +
    Date.now();
  const type = format === 'zip' ? 'application/zip' : mime[format];
  const options = {
    url: 'data:' + type + ';base64,' + file,
    type,
    filename: Platform.OS === 'ios' ? name + '.' + format : name,
    // RNShareFileProvider exposes cache-path, not external-cache-path.
    useInternalStorage: true,
    failOnCancel: false,
  };
  try {
    await Share.open(options);
  } catch {
    throw new Error('FIO_SHARE_FAILED');
  }
}

export function exportError(error: unknown, br: boolean) {
  const message = error instanceof Error ? error.message : '';
  if (message.includes('FIO_REFRESH'))
    return br
      ? 'O projeto mudou. Reabra o projeto para exportar a versão atual.'
      : 'El proyecto cambió. Vuelve a abrirlo para exportar la versión actual.';
  if (message === 'FIO_SHARE_FAILED')
    return br
      ? 'O arquivo está pronto, mas não consegui abrir o menu de compartilhamento. Toque no formato de novo. Não precisa registrar nada outra vez.'
      : 'El archivo está listo, pero no pude abrir el menú para compartir. Toca el formato otra vez. No hace falta volver a guardar los registros.';
  return br
    ? 'Não consegui obter o arquivo. Tente exportar de novo. Seus registros não mudaram.'
    : 'No pude obtener el archivo. Intenta exportarlo de nuevo. Tus registros no cambiaron.';
}
