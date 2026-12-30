import React, { useEffect, useRef, useState } from 'react';
import { AppState } from 'react-native';
import { useQuery } from '@apollo/client';
import { GET_ME } from '../apollo/queries';
import { useAuth } from '../contexts/AuthContext';
import { ConfioIcpModal } from './ConfioIcpModal';
import { ConfioRatingModal } from './ConfioRatingModal';
import { useModalTurn } from '../setup/modalTurns';

// Closed by the person: not asked again until the app restarts, whatever the
// server heard ("Saltar" with no stars sends nothing). Kept up, it would hold
// the wallet's recovery back for good.
const closedPrompts = new Set<string>();

/**
 * Server-driven modal coordinator. Reads `me.pendingModal` and renders at most
 * one modal at a time — ICP > RATING > NONE — per the server's priority.
 *
 * IMPORTANT: only the active modal is mounted. Rendering two RN <Modal>
 * siblings (one visible, one hidden) on Android can leave a phantom native
 * window that intercepts touches on the visible one.
 */
export const OnboardingModalCoordinator: React.FC = () => {
    const { isAuthenticated } = useAuth();
    const { data, refetch } = useQuery(GET_ME, {
        skip: !isAuthenticated,
        fetchPolicy: 'cache-and-network',
    });

    // refetch is a new function reference each render; keep it in a ref so the
    // AppState listener can read the latest without rebinding on every Apollo
    // cache update.
    const refetchRef = useRef(refetch);
    refetchRef.current = refetch;

    useEffect(() => {
        if (!isAuthenticated) return;
        const sub = AppState.addEventListener('change', state => {
            if (state === 'active') {
                refetchRef.current().catch(() => { });
            }
        });
        return () => sub.remove();
    }, [isAuthenticated]);

    const [, redraw] = useState(0);
    const asked = (isAuthenticated && data?.me?.pendingModal) || 'NONE';
    const askedKey = `${data?.me?.id}:${asked}`;
    const pending = closedPrompts.has(askedKey) ? 'NONE' : asked;
    // Shown once the wallet's recovery is off the screen.
    const shown = useModalTurn(pending === 'ICP' || pending === 'RATING');

    if (!isAuthenticated || !shown) return null;

    const onClose = () => {
        closedPrompts.add(askedKey);
        // What comes next is asked once the answer is in: asked now, the server
        // could still name this one, and be heard last.
        redraw(count => count + 1);
    };

    if (pending === 'ICP') {
        return <ConfioIcpModal visible onClose={onClose} />;
    }
    if (pending === 'RATING') {
        return <ConfioRatingModal visible onClose={onClose} />;
    }
    return null;
};
