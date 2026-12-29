import React from 'react';
import {StyleSheet, Text, View} from 'react-native';
import FioScene from './FioScene';

export default function PhotoProgress({br}: {br: boolean}) {
  return (
    <View
      testID="fio-attaching"
      accessible
      accessibilityLiveRegion="polite"
      accessibilityState={{busy: true}}
      style={styles.row}>
      <FioScene scene="search" waiting slideIn={false} size={52} />
      <Text style={styles.label}>
        {br ? 'Fío está preparando a foto…' : 'Fío está preparando la foto…'}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    marginHorizontal: 14,
    marginVertical: 4,
    paddingHorizontal: 12,
    borderRadius: 20,
    gap: 8,
    backgroundColor: '#ECFDF5',
  },
  label: {flexShrink: 1, color: '#065F46', fontSize: 15, fontWeight: '600'},
});
