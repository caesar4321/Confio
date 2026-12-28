import React from 'react';
import {Pressable, Text} from 'react-native';
import renderer, {act} from 'react-test-renderer';
import FioControls from '../FioControls';
const mockInv = {canInvite:true,isFree:true,left:0,username:'ana'};
jest.mock('../../components/smartAccount/useSmartRead',()=>({useSmartRead:()=>({data:mockInv})}));
jest.mock('../../services/smartAccount',()=>({fetchSmartAccountInvitations:jest.fn()}));
jest.mock('react-native-vector-icons/Feather',()=> 'Icon');
jest.mock('@apollo/client',()=>({
  gql:()=>'',useMutation:()=>[jest.fn(),{}],
  useQuery:()=>({data:{fioRecentPayout:'350 MXN',fioPreferences:{hour:9,zone:'America/La_Paz'}}}),
}));

test.each([0,2])('collect uses the invoice screen and repeat only drafts, invites left %s',left=>{
  mockInv.left=left;
  const draft=jest.fn(), open=jest.fn();
  let tree!:renderer.ReactTestRenderer;
  act(()=>{tree=renderer.create(<FioControls br={false} money draft={draft} open={open}/>);});
  const press=(title:string)=>act(()=>{
    const button=tree.root.findAllByType(Pressable).find(p=>p.findAllByType(Text).some(t=>String(t.props.children).includes(title)));
    expect(button).toBeTruthy();
    button!.props.onPress();
  });
  press('Mi Fío');
  press('Preparar otro envío');
  expect(draft).toHaveBeenCalledWith(expect.stringContaining('350 MXN'));
  expect(open).not.toHaveBeenCalled();
  press('Cobrar a un cliente');
  expect(draft).toHaveBeenLastCalledWith(expect.stringContaining('sin enviarlo'));
  press('Crear enlace');
  expect(open).toHaveBeenLastCalledWith('charge');
  press(left ? 'Regalar Cuenta inteligente' : 'Recomendar Confío');
  expect(open).toHaveBeenLastCalledWith('invite');
  act(()=>tree.unmount());
});
