import React, { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQuery, gql } from '@apollo/client';
import { Helmet } from 'react-helmet';
import { useLanguage } from '../../contexts/LanguageContext';
import './Verification.css';
import { copyrightYear } from '../../copyrightYear';

const VERIFY_TRANSACTION = gql`
  query VerifyTransaction($transactionHash: String!) {
    verifyTransaction(transactionHash: $transactionHash) {
        isValid
        status
        transactionHash
        amount
        currency
        timestamp
        senderName
        recipientNameMasked
        recipientPhoneMasked
        verificationMessage
        transactionType
        metadata
    }
  }
`;

const TransactionVerificationPage = () => {
    const { hash } = useParams();
    const { t, language } = useLanguage();
    const { loading, error, data } = useQuery(VERIFY_TRANSACTION, {
        variables: { transactionHash: hash },
        skip: !hash,
        fetchPolicy: 'network-only'
    });

    const [formattedDate, setFormattedDate] = useState('');
    const [parsedMetadata, setParsedMetadata] = useState({});

    useEffect(() => {
        if (data?.verifyTransaction?.timestamp) {
            const d = new Date(data.verifyTransaction.timestamp);
            setFormattedDate(d.toLocaleDateString(language === 'pt' ? 'pt-BR' : 'es-AR', {
                year: 'numeric',
                month: 'long',
                day: 'numeric',
                hour: '2-digit',
                minute: '2-digit'
            }));
        }
        if (data?.verifyTransaction?.metadata) {
            try {
                setParsedMetadata(JSON.parse(data.verifyTransaction.metadata));
            } catch (e) {
                console.error('Error parsing metadata', e);
            }
        }
    }, [data, language]);

    if (loading) return (
        <div className="verification-container loading">
            <div className="spinner"></div>
            <p className="loading-text">{t('Verificando transacción...')}</p>
        </div>
    );

    const result = data?.verifyTransaction;
    const isValid = result?.isValid;
    const isRevoked = result?.status === 'REVOKED';

    // Helper to get labels based on type
    const getLabels = (type) => {
        switch (type) {
            case 'PAYROLL':
                return {
                    verifiedTitle: t('Comprobante de Nómina Verificado'),
                    sender: t('Empresa'),
                    recipient: t('Empleado'),
                    message: t('Pago de nómina verificado')
                };
            case 'PAYMENT':
                return {
                    verifiedTitle: t('Comprobante de Pago Verificado'),
                    sender: t('Pagador'),
                    recipient: t('Comercio'),
                    message: t('Pago a comercio verificado')
                };
            case 'TRANSFER':
            default:
                return {
                    verifiedTitle: t('Comprobante de Transacción Verificado'),
                    sender: t('Remitente'),
                    recipient: t('Destinatario'),
                    message: t('Transacción verificada')
                };
        }
    };

    const labels = getLabels(result?.transactionType);

    // Fallback for invalid hash or error
    if (!result || error) {
        return (
            <div className="verification-container invalid">
                <Helmet>
                    <title>{t('Verificación Fallida')} | Confío</title>
                </Helmet>
                <div className="verification-card">
                    <div className="status-icon-circle error">
                        <i className="fas fa-times"></i>
                    </div>
                    <h1>{t('No encontrada')}</h1>
                    <p className="verification-message">
                        {t('No pudimos encontrar esta transacción en nuestros registros. El código puede ser incorrecto o la transacción no existe.')}
                    </p>
                    <div className="hash-box">
                        <div className="hash-label">{t('Código consultado:')}</div>
                        <div className="hash-value">{hash}</div>
                    </div>
                </div>
            </div>
        );
    }

    return (
        <div className={`verification-container ${isValid ? 'valid' : 'revoked'}`}>
            <Helmet>
                <title>{isValid ? labels.verifiedTitle : t('Transacción Revocada')} | Confío</title>
                <meta name="theme-color" content={isValid ? '#10B981' : '#EF4444'} />
            </Helmet>

            <div className="verification-card">
                <div className="security-banner-web">
                    <i className="fas fa-lock"></i> confio.lat <i className="fas fa-check-circle"></i>
                </div>

                <div className="status-section">
                    <div className={`status-icon-circle ${isValid ? 'success' : 'revoked'}`}>
                        <i className={`fas ${isValid ? 'fa-check' : 'fa-exclamation-triangle'}`}></i>
                    </div>
                    <h2 className={`status-title ${isValid ? 'text-success' : 'text-danger'}`}>
                        {isValid ? t('Comprobante Validado') : (isRevoked ? t('Transacción Revocada') : t('Transacción Inválida'))}
                    </h2>
                    <p className="verification-subtext">{result.verificationMessage || labels.message}</p>
                </div>

                {isValid && (
                    <div className="details-card">
                        <div className="amount-section">
                            <span className="amount-label">{t('Monto Total')}</span>
                            <div className="amount-display">
                                {result.amount} <small>{result.currency === 'CUSD' ? 'cUSD' : result.currency}</small>
                            </div>
                            <div className="date-display">{formattedDate}</div>
                        </div>

                        <div className="info-row">
                            <div className="info-col">
                                <label>{labels.sender}</label>
                                <div className="info-value strong">{result.senderName}</div>
                            </div>
                            <div className="info-col text-right">
                                <label>{labels.recipient}</label>
                                <div className="info-value masked">
                                    {result.recipientNameMasked}
                                    {result.recipientPhoneMasked && <span className="phone-sub">{result.recipientPhoneMasked}</span>}
                                </div>
                            </div>
                        </div>

                        {(parsedMetadata?.referenceId || parsedMetadata?.memo) && <div className="divider"></div>}

                        {parsedMetadata?.referenceId && (
                            <div className="info-row single">
                                <label>{t('Referencia')}</label>
                                <div className="info-value">{parsedMetadata.referenceId}</div>
                            </div>
                        )}

                        {parsedMetadata?.memo && (
                            <div className="info-row single">
                                <label>{t('Concepto')}</label>
                                <div className="info-value">{parsedMetadata.memo}</div>
                            </div>
                        )}

                        <div className="divider"></div>



                        <div className="certification-badge">
                            <i className="fas fa-shield-alt"></i>
                            <span>{t('Confío certifica la autenticidad de este comprobante.')}</span>
                        </div>
                    </div>
                )}

                <div className="verification-footer">
                    <p>Confío &copy; {copyrightYear()}</p>
                </div>
            </div>
        </div>
    );
};

export default TransactionVerificationPage;
