import React from 'react';
import {
  View,
  StyleSheet,
  Modal,
  ActivityIndicator,
  Platform,
  ScrollView,
  TouchableOpacity,
} from 'react-native';
import { useIsFocused } from '@react-navigation/native';
import { Text } from './common/AppText';
import { useModalCardLayout } from '../hooks/useModalCardLayout';
import { useDriveRecoveryOpen, useModalTurn } from '../setup/modalTurns';

interface AutoSwapModalProps {
    visible: boolean;
    // 'USDT' is the BSC savings mint (leg C): USDT already at the user's
    // address becoming cUSD+. Same contract as the Algorand auto-swaps —
    // background work the user did not initiate, so it gets the same spinner.
    assetType: 'ALGO' | 'USDC' | 'USDT' | null;
    mode?: 'processing' | 'wallet_recovery_required';
    onClose?: () => void;
}

const AutoSwapModal: React.FC<AutoSwapModalProps> = ({
    visible,
    assetType,
    mode = 'processing',
    onClose
}) => {
    const needsRecovery = mode === 'wallet_recovery_required';
    const layout = useModalCardLayout();
    // Not over the wallet's recovery, which waits for a conversion in turn. The
    // warning gives way to it instead: recovering is what it asks for.
    const recovering = useDriveRecoveryOpen();
    // Home keeps its own under the account's screen, where iOS shows nothing:
    // the recovery would wait for it.
    const wanted = useIsFocused() && visible;
    const converting = useModalTurn(wanted && !needsRecovery);
    const shown = needsRecovery ? wanted && !recovering : converting;

    const footer = needsRecovery && onClose ? (
        <View style={styles.footer} onLayout={layout.onFooterLayout}>
            <TouchableOpacity style={styles.primaryButton} onPress={onClose}>
                <Text style={styles.primaryButtonText}>Entendido</Text>
            </TouchableOpacity>
        </View>
    ) : null;

    return (
        <Modal
            visible={shown}
            transparent
            animationType="fade"
            statusBarTranslucent
        >
            <View style={[styles.overlay, { paddingTop: layout.paddingTop, paddingBottom: layout.paddingBottom }]}>
                <View style={[styles.modalContainer, { maxHeight: layout.maxHeight }]}>
                    <ScrollView
                        style={styles.scrollView}
                        contentContainerStyle={styles.content}
                        bounces={false}
                        showsVerticalScrollIndicator
                    >
                    <View style={styles.animationContainer}>
                        {needsRecovery ? (
                            <Text style={styles.iconText}>!</Text>
                        ) : (
                            <ActivityIndicator size="large" color="#34D399" />
                        )}
                    </View>

                    <Text style={styles.title}>
                        {needsRecovery
                            ? 'Revisa tu billetera'
                            : assetType === 'USDT'
                                ? 'Sumando a tu ahorro'
                                : 'Optimizando tu billetera'}
                    </Text>

                    <Text style={styles.subtitle}>
                        {needsRecovery
                            ? 'No pudimos firmar la conversión automática. Actualiza la app, vuelve a abrir Confío e inicia sesión otra vez. Si continúa, restaura o activa tu respaldo desde Perfil.'
                            : assetType === 'ALGO'
                                ? 'Convirtiendo tu depósito de ALGO a cUSD para proteger su valor...'
                                : assetType === 'USDT'
                                    ? 'Sumando tu depósito a tu ahorro para que empiece a rendir...'
                                    : 'Convirtiendo tu depósito de USDC a cUSD sin comisiones...'}
                    </Text>

                    <Text style={styles.note}>
                        {needsRecovery
                            ? 'Tus fondos siguen seguros en tu billetera.'
                            : 'Este proceso es automático y tomará unos segundos.'}
                    </Text>

                    {layout.inlineFooter && footer}
                    </ScrollView>
                    {!layout.inlineFooter && footer}
                </View>
            </View>
        </Modal>
    );
};

const styles = StyleSheet.create({
    overlay: {
        flex: 1,
        backgroundColor: 'rgba(0, 0, 0, 0.6)',
        justifyContent: 'center',
        alignItems: 'center',
        paddingHorizontal: 24,
    },
    modalContainer: {
        backgroundColor: '#fff',
        borderRadius: 24,
        width: '100%',
        maxWidth: 340,
        ...Platform.select({
            ios: {
                shadowColor: '#000',
                shadowOffset: { width: 0, height: 4 },
                shadowOpacity: 0.15,
                shadowRadius: 12,
            },
            android: {
                elevation: 8,
            },
        }),
    },
    scrollView: {
        flexShrink: 1,
    },
    content: {
        padding: 32,
        alignItems: 'center',
    },
    footer: {
        paddingHorizontal: 32,
        paddingBottom: 32,
    },
    animationContainer: {
        width: 80,
        height: 80,
        borderRadius: 40,
        backgroundColor: '#ECFDF5',
        justifyContent: 'center',
        alignItems: 'center',
        marginBottom: 20,
    },
    title: {
        fontSize: 20,
        fontWeight: '700',
        color: '#111827',
        marginBottom: 12,
        textAlign: 'center',
    },
    subtitle: {
        fontSize: 15,
        color: '#4B5563',
        textAlign: 'center',
        marginBottom: 16,
        lineHeight: 22,
    },
    note: {
        fontSize: 13,
        color: '#9CA3AF',
        textAlign: 'center',
        fontStyle: 'italic',
    },
    iconText: {
        color: '#DC2626',
        fontSize: 34,
        fontWeight: '800',
        lineHeight: 40,
    },
    primaryButton: {
        backgroundColor: '#34D399',
        borderRadius: 8,
        minHeight: 44,
        paddingHorizontal: 24,
        alignItems: 'center',
        justifyContent: 'center',
        alignSelf: 'stretch',
    },
    primaryButtonText: {
        color: '#FFFFFF',
        fontSize: 15,
        fontWeight: '700',
        textAlign: 'center',
    }
});

export default AutoSwapModal;
